# -*- coding: utf-8 -*-
"""场地 graph:把 ANYPlace 导出的道路中心线还原成半边数据结构(half-edge)。

这是本技能的核心交付:从 `Site.roads` 的中心线出发,建立一张平面图——

    节点 node       路口/端头(端点按容差吸附,交叉处平面化切分)
    半边 half-edge  每条路段拆成一对方向相反的半边(twin 互指)
    面 face         半边环游圈出的街区(bounded)+ 每个连通分量一个外部面

建筑与地块按位置挂到最小的包含面上,于是"每个街区有多少楼、多少地、
覆盖率多少"这类问题就是一次求和。所有几何都是 shapely 对象(Polygon /
LineString / Point,世界系米),拿去生成设计可以直接用。

实现要点(纯 shapely,无第三方图库):

- 端点吸附:OSM 数据里"视觉相接、坐标不重合"的路口很多,端点按
  `snap_tol`(默认 1 m;顶点本身带 ±0.5 m 整米量化)聚类成锚点;
- 平面化:A 路中间穿过 B 路的交叉点也切分(路口语义优先);
- 旋转系统(rotation system):每个节点的出边按方位角升序(CCW)排列,
  面环游规则 `next(h) = σ_prev(twin(h))` —— 有界面逆时针、外部面顺时针;
- 悬空路(死胡同)让面环游"折返"自身,自环(无路口的环路)是一个自环边,
  两者由同一套环游规则天然覆盖;
- 面多边形:对有界面的半边集合做 unary_union + polygonize,环路自动
  成面、折返的悬空段自然丢弃(零面积),比手工构环更稳;
- 嵌套分量(环路里又有独立环路):内部分量的外部面环是外部分量
  有界面的洞,用 contains 判定后 difference 进面多边形。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Optional

from shapely.geometry import LineString, Point, Polygon
from shapely.ops import polygonize, substring, unary_union
from shapely.strtree import STRtree

import anyplace_io as aio

SNAP_TOL_DEFAULT = 1.0   # 端点吸附容差(米);archijson 顶点本身带 ±0.5 m 整米量化
MIN_PIECE_M = 0.05       # 切分后的最短路段,更短的丢弃
NODE_KEY_ND = 6          # 节点坐标取整位数(吸附后坐标精确一致,1e-6 m 足够)


# ---------------------------------------------------------------------------
# 数据模型
# ---------------------------------------------------------------------------

@dataclass
class GraphNode:
    """路口 / 端头节点。"""
    id: int
    x: float
    y: float
    out: list[int] = field(default_factory=list)   # 出边(半边)id,已按方位角 CCW 排序

    @property
    def degree(self) -> int:
        """度 = 出边数(自环边在 out 里出现两次)。"""
        return len(self.out)

    @property
    def point(self) -> Point:
        return Point(self.x, self.y)


@dataclass
class HalfEdge:
    """有向半边:twin 成对;nxt/prv 是同一面环游上的后继/前驱。"""
    id: int
    origin: int                    # 起点节点 id
    target: int                    # 终点节点 id
    twin: int                      # 反向半边 id(构造时 = id ^ 1)
    face: int                      # 所属面 id(构建后填)
    nxt: int                       # 面环游的下一个半边(构建后填)
    prv: int                       # 面环游的上一个半边(构建后填)
    line: LineString               # 几何:origin → target 折线(弯道保留原顶点)
    road_index: int                # 来源 site.roads 下标;-1 = 图框环(bbox_ring)边界边
    length_m: float

    @property
    def is_self_loop(self) -> bool:
        return self.origin == self.target

    def rotation_prev(self, g: "SiteGraph") -> int:
        """origin 节点处,本半边在 CCW 出边序里的前一条出边(面环游规则用)。"""
        outs = g.nodes[self.origin].out
        return outs[(outs.index(self.id) - 1) % len(outs)]


@dataclass
class GraphFace:
    """面:半边环游圈出的街区(bounded)或外部(exterior)。"""
    id: int
    boundary: int                                  # 边界上任一半边 id
    halfedges: list[int] = field(default_factory=list)
    is_outer: bool = False                         # True = 外部面(无 polygon)
    polygon: Optional[Polygon] = None              # 外部面为 None;有界面含嵌套洞
    buildings: list[int] = field(default_factory=list)   # 挂接的 site.buildings 下标
    blocks: list[int] = field(default_factory=list)      # 挂接的 site.blocks 下标

    @property
    def area_m2(self) -> float:
        return self.polygon.area if self.polygon is not None else 0.0


@dataclass
class SiteGraph:
    """一次导出的场地 graph(半边结构)。几何:世界系(米,+x 东 +y 北)。"""
    site: "aio.Site"
    snap_tol: float = SNAP_TOL_DEFAULT
    nodes: list[GraphNode] = field(default_factory=list)
    halfedges: list[HalfEdge] = field(default_factory=list)
    faces: list[GraphFace] = field(default_factory=list)
    building_face: dict[int, int] = field(default_factory=dict)    # 建筑下标 → 面 id
    block_face: dict[int, int] = field(default_factory=dict)       # 地块下标 → 面 id
    unassigned_buildings: list[int] = field(default_factory=list)  # 落在网络之外的建筑
    unassigned_blocks: list[int] = field(default_factory=list)
    issues: list[tuple[str, str]] = field(default_factory=list)    # (code, detail)
    n_crossing_splits: int = 0             # 平面化时在交叉处新增的切分数
    n_components: int = 0                  # 路网连通分量数

    # -- 查询 ---------------------------------------------------------------

    def edge_ids(self) -> list[int]:
        """无向边的半边 id(半边成对相邻存放,取偶数即可)。"""
        return [h.id for h in self.halfedges[::2]]

    def face_stats(self, face_id: int) -> dict:
        """一个面的布局数字:面积 / 挂接建筑 / 占地 / GFA / 覆盖率 / 容积率。"""
        f = self.faces[face_id]
        fp = sum(self.site.buildings[i].footprint_area_m2 for i in f.buildings)
        gfa = sum(self.site.buildings[i].gfa_m2 for i in f.buildings)
        blk = sum(self.site.blocks[i].area_m2 for i in f.blocks)
        return {
            "face_id": face_id, "area_m2": f.area_m2,
            "n_buildings": len(f.buildings), "footprint_m2": fp,
            "gfa_m2": gfa, "n_blocks": len(f.blocks), "block_area_m2": blk,
            "coverage": fp / f.area_m2 if f.area_m2 else None,
            "far": gfa / f.area_m2 if f.area_m2 else None,
        }

    def face_at(self, x: float, y: float) -> Optional[int]:
        """坐标落在哪个街区面(最小包含;不在任何面里返回 None)。"""
        best, best_area = None, float("inf")
        p = Point(x, y)
        for f in self.faces:
            if f.is_outer or f.polygon is None or f.polygon.is_empty:
                continue
            if f.polygon.contains(p) and f.polygon.area < best_area:
                best, best_area = f.id, f.polygon.area
        return best

    # -- 汇总 ---------------------------------------------------------------

    def summarize(self) -> dict:
        bounded = [f for f in self.faces if not f.is_outer]
        dangling = sum(1 for n in self.nodes if n.degree == 1)
        self_loops = sum(1 for h in self.halfedges if h.is_self_loop and h.id % 2 == 0)
        stats = [self.face_stats(f.id) for f in bounded]
        footprint_in = sum(s["footprint_m2"] for s in stats)
        area_sum = sum(s["area_m2"] for s in stats)
        codes = [c for c, _ in self.issues]
        return {
            "nodes": len(self.nodes),
            "edges": len(self.halfedges) // 2,
            "halfedges": len(self.halfedges),
            "self_loops": self_loops,
            "faces_bounded": len(bounded),
            "faces_outer": sum(1 for f in self.faces if f.is_outer),
            "components": self.n_components,
            "dangling_nodes": dangling,
            "crossing_splits": self.n_crossing_splits,
            "snap_tol": self.snap_tol,
            "face_area_m2": area_sum,
            "buildings_total": len([b for b in self.site.buildings
                                    if not b.polygon.is_empty]),
            "buildings_assigned": len(self.building_face),
            "blocks_total": len([b for b in self.site.blocks if not b.polygon.is_empty]),
            "blocks_assigned": len(self.block_face),
            "footprint_in_faces_m2": footprint_in,
            "coverage_faces": footprint_in / area_sum if area_sum else None,
            "issues": {c: codes.count(c) for c in dict.fromkeys(codes)},
        }

    def invariant_check(self) -> list[str]:
        """半边结构一致性自检(测试与教学用):twin 互指、环游闭合、面唯一。"""
        errs: list[str] = []
        for h in self.halfedges:
            t = self.halfedges[h.twin]
            if t.twin != h.id:
                errs.append(f"halfedge {h.id}: twin 不互指")
            if t.origin != h.target or t.target != h.origin:
                errs.append(f"halfedge {h.id}: twin 端点不匹配")
            if not 0 <= h.face < len(self.faces):
                errs.append(f"halfedge {h.id}: 面未分配")
        for f in self.faces:
            seq = f.halfedges
            if not seq:
                errs.append(f"face {f.id}: 空环游")
                continue
            for i, hid in enumerate(seq):
                if self.halfedges[hid].face != f.id:
                    errs.append(f"face {f.id}: 含异面半边 {hid}")
                if self.halfedges[seq[(i + 1) % len(seq)]].prv != hid:
                    errs.append(f"face {f.id}: prv 链断裂于 {hid}")
        seen: set[int] = set()
        for f in self.faces:
            for hid in f.halfedges:
                if hid in seen:
                    errs.append(f"halfedge {hid} 出现在多个面")
                seen.add(hid)
        return errs


# ---------------------------------------------------------------------------
# 构建工具(吸附 / 切分 / 环游)
# ---------------------------------------------------------------------------

class _UF:
    def __init__(self) -> None:
        self.p: dict[int, int] = {}

    def find(self, x: int) -> int:
        p = self.p
        p.setdefault(x, x)
        root = x
        while p[root] != root:
            root = p[root]
        while p[x] != root:
            p[x], x = root, p[x]
        return root

    def union(self, a: int, b: int) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.p[ra] = rb


def _cluster_endpoints(lines: list[LineString],
                       tol: float) -> tuple[dict, dict[int, tuple[float, float]]]:
    """所有路段端点按 tol 聚类 → (端点→簇根, 簇根→锚点坐标)。

    簇内锚点取均值;单点簇锚点 = 原坐标(零位移)。
    """
    eps: list[tuple[int, int, tuple[float, float]]] = []
    for i, ln in enumerate(lines):
        cs = list(ln.coords)
        eps.append((i, 0, (cs[0][0], cs[0][1])))
        eps.append((i, 1, (cs[-1][0], cs[-1][1])))
    uf = _UF()
    cell = max(tol, 1e-9)
    grid: dict[tuple[int, int], list[int]] = {}
    for eid, (_, _, (x, y)) in enumerate(eps):
        grid.setdefault((math.floor(x / cell), math.floor(y / cell)), []).append(eid)
    for eid, (_, _, (x, y)) in enumerate(eps):
        kx, ky = math.floor(x / cell), math.floor(y / cell)
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for other in grid.get((kx + dx, ky + dy), ()):
                    if other <= eid:
                        continue
                    ox, oy = eps[other][2]
                    if math.hypot(ox - x, oy - y) <= tol:
                        uf.union(eid, other)
    members: dict[int, list[int]] = {}
    for eid in range(len(eps)):
        members.setdefault(uf.find(eid), []).append(eid)
    anchor: dict[int, tuple[float, float]] = {}
    for root, ids in members.items():
        anchor[root] = (sum(eps[m][2][0] for m in ids) / len(ids),
                        sum(eps[m][2][1] for m in ids) / len(ids))
    cluster_of = {(i, e): uf.find(eid) for eid, (i, e, _) in enumerate(eps)}
    return cluster_of, anchor


def _iter_points(geom):
    """intersection 结果里的全部点(点 / 多点 / 几何集合;线性部分取端点)。"""
    if geom.is_empty:
        return
    if geom.geom_type == "Point":
        yield geom
    elif geom.geom_type == "MultiPoint":
        yield from geom.geoms
    elif geom.geom_type == "GeometryCollection":
        for g in geom.geoms:
            yield from _iter_points(g)
    elif geom.geom_type in ("LineString", "LinearRing"):
        yield from (Point(c) for c in geom.boundary.coords)
    elif geom.geom_type == "MultiLineString":
        for g in geom.geoms:
            yield from _iter_points(g)


def _shoelace(ring: list[tuple[float, float]]) -> float:
    """带符号面积(逆时针为正)。"""
    s = 0.0
    for i in range(len(ring) - 1):
        x1, y1 = ring[i]
        x2, y2 = ring[i + 1]
        s += x1 * y2 - x2 * y1
    return s / 2.0


def _walk_ring(walk: list[HalfEdge]) -> list[tuple[float, float]]:
    """面环游的半边序列 → 闭合坐标环(弯道顶点全保留,折返段自然抵消)。"""
    pts: list[tuple[float, float]] = []
    for h in walk:
        cs = list(h.line.coords)
        pts.extend((c[0], c[1]) for c in cs[:-1])   # 末点 = 下一条的起点
    if pts:
        pts.append(pts[0])
    return pts


# ---------------------------------------------------------------------------
# 构建
# ---------------------------------------------------------------------------

def build_site_graph(site: "aio.Site",
                     snap_tol: float = SNAP_TOL_DEFAULT) -> SiteGraph:
    """从 site.roads 的中心线建半边场地 graph;建筑/地块挂接到街区面。

    步骤:端点吸附 → 交叉平面化 → 切段 → 节点/半边 → 旋转系统 →
    面环游 → 面多边形 → 嵌套洞 → 挂接。纯 shapely;百条道路的场地瞬间完成。
    """
    g = SiteGraph(site=site, snap_tol=snap_tol)
    lines = [r.line for r in site.roads
             if not r.line.is_empty and r.line.geom_type == "LineString"
             and len(r.line.coords) >= 2]
    n_roads = len(lines)
    if site.bbox_ring is not None and not site.bbox_ring.is_empty:
        # 新版导出携带图框环(properties.type='bbox'):并入作外部边界,
        # 边界街区不再因图框缺失而开敞(Nanjing 旧文件 19 面,新导出可望接近地块数)
        ring = LineString(site.bbox_ring.exterior)
        if ring.length >= 3:
            lines.append(ring)
            g.issues.append(("bbox_boundary",
                             "图框环已并入作外部边界(road_index=-1 的边),边界街区可以闭合"))
    if not lines:
        g.issues.append(("road_network_empty", "site.roads 没有可用的道路中心线"))
        return g

    # 1) 端点吸附聚类
    cluster_of, anchor = _cluster_endpoints(lines, snap_tol)

    # 2) 每条线的切分参数:端点锚 + 他线端点锚投影(T 型路口)+ 交叉平面化
    pieces: list[tuple[list[tuple[float, float]], int]] = []
    for i, ln in enumerate(lines):
        own = {cluster_of[(i, 0)], cluster_of[(i, 1)]}
        params: list[tuple[float, tuple[float, float]]] = [
            (0.0, anchor[cluster_of[(i, 0)]]),
            (ln.length, anchor[cluster_of[(i, 1)]])]
        for root, a in anchor.items():
            if root in own:
                continue
            p = Point(a)
            if ln.distance(p) <= snap_tol:
                params.append((ln.project(p), a))
        for j, other in enumerate(lines):
            if j == i or not ln.envelope.intersects(other.envelope):
                continue
            for pt in _iter_points(ln.intersection(other)):
                t = ln.project(pt)
                if min(t, ln.length - t) <= snap_tol:
                    continue   # 端点附近由吸附覆盖,不重复切
                params.append((t, (pt.x, pt.y)))
                if j > i:
                    g.n_crossing_splits += 1   # 同一交叉只计一次
        params.sort(key=lambda t: t[0])
        merged: list[tuple[float, tuple[float, float]]] = []
        for t, a in params:
            if merged and t - merged[-1][0] < 1e-7:
                continue   # 重合参数保留最先者(端点参数最先入列)
            merged.append((t, a))

        # 3) 切段;段端点换成锚点精确坐标 → 节点合并才可靠
        for (t0, a0), (t1, a1) in zip(merged, merged[1:]):
            if t1 - t0 < MIN_PIECE_M:
                continue
            seg = substring(ln, t0, t1)
            if seg.is_empty or seg.geom_type != "LineString":
                continue
            cs = list(seg.coords)
            cs[0] = a0
            cs[-1] = a1
            pieces.append(([(c[0], c[1]) for c in cs], i if i < n_roads else -1))

    # 4) 节点 + 半边(twin 相邻成对:id ^ 1)
    node_key: dict[tuple[float, float], int] = {}

    def get_node(x: float, y: float) -> int:
        key = (round(x, NODE_KEY_ND), round(y, NODE_KEY_ND))
        if key not in node_key:
            node_key[key] = len(g.nodes)
            g.nodes.append(GraphNode(len(g.nodes), key[0], key[1]))
        return node_key[key]

    for cs, li in pieces:
        if len(cs) < 2:
            continue
        n0, n1 = get_node(*cs[0]), get_node(*cs[-1])
        line = LineString(cs)
        if n0 == n1 and line.length < MIN_PIECE_M:
            continue   # 退化自环
        hid = len(g.halfedges)
        g.halfedges.append(HalfEdge(hid, n0, n1, hid ^ 1, -1, -1, -1,
                                    line, li, line.length))
        g.halfedges.append(HalfEdge(hid + 1, n1, n0, hid, -1, -1, -1,
                                    LineString(cs[::-1]), li, line.length))
    if not g.halfedges:
        g.issues.append(("road_network_empty", "切分后没有可用路段"))
        return g

    # 5) 旋转系统:每节点出边按方位角升序(CCW)
    for h in g.halfedges:
        g.nodes[h.origin].out.append(h.id)
    for n in g.nodes:
        def _angle(hid: int, _n: GraphNode = n) -> float:
            for px, py in g.halfedges[hid].line.coords[1:]:
                dx, dy = px - _n.x, py - _n.y
                if dx or dy:
                    return math.atan2(dy, dx)
            return 0.0   # 整条链与节点重合(退化),方向任意
        n.out.sort(key=_angle)

    # 6) 面环游:next(h) = σ_prev(twin(h));有界面 CCW(面积正),外部面 CW(负)
    face_of = [-1] * len(g.halfedges)
    cap = 2 * len(g.halfedges) + 8
    for h0 in g.halfedges:
        if face_of[h0.id] != -1:
            continue
        f = len(g.faces)
        walk: list[int] = []
        cur = h0
        while len(walk) <= cap:
            face_of[cur.id] = f
            walk.append(cur.id)
            twin = g.halfedges[cur.twin]
            cur = g.halfedges[twin.rotation_prev(g)]
            if cur.id == h0.id:
                break
        g.faces.append(GraphFace(f, h0.id, walk))
    for f in g.faces:   # nxt / prv(面环游链)
        seq = f.halfedges
        for k, hid in enumerate(seq):
            g.halfedges[hid].face = f.id
            g.halfedges[hid].nxt = seq[(k + 1) % len(seq)]
            g.halfedges[hid].prv = seq[(k - 1) % len(seq)]

    # 7) 面多边形:有界面由自身半边 polygonize(折返悬空段零面积自然丢弃)
    ext_rings: list[list[tuple[float, float]]] = []
    for f in g.faces:
        ring = _walk_ring([g.halfedges[hid] for hid in f.halfedges])
        if len(ring) < 4 or _shoelace(ring) <= 1e-9:
            f.is_outer = True
            if len(ring) >= 4:
                ext_rings.append(ring)
            continue
        cells = list(polygonize(unary_union(
            [g.halfedges[hid].line for hid in f.halfedges])))
        if cells:
            f.polygon = unary_union(cells) if len(cells) > 1 else cells[0]
        if f.polygon is None or f.polygon.is_empty:
            f.is_outer = True
    # 洞:嵌套分量的外部环,完整落在某个有界面内的,归入最小包含面
    for ring in ext_rings:
        rline = LineString(ring)
        best, best_area = None, float("inf")
        for f in g.faces:
            if f.is_outer or f.polygon is None or not f.polygon.contains(rline):
                continue
            if f.polygon.area < best_area:
                best, best_area = f, f.polygon.area
        if best is not None:
            best.polygon = best.polygon.difference(Polygon(ring))
    for f in g.faces:
        if f.polygon is not None and f.polygon.is_empty:
            f.polygon = None
            f.is_outer = True

    # 8) 连通分量
    uf = _UF()
    for h in g.halfedges[::2]:
        uf.union(h.origin, h.target)
    g.n_components = len({uf.find(n.id) for n in g.nodes})

    # 9) 挂接:建筑/地块 representative_point → 最小包含有界面
    cand = [f for f in g.faces if not f.is_outer and f.polygon is not None
            and not f.polygon.is_empty]
    tree = STRtree([f.polygon for f in cand]) if cand else None

    def _attach(items, into: dict, miss: list) -> None:
        for idx, poly in items:
            if poly is None or poly.is_empty or tree is None:
                miss.append(idx)
                continue
            # shapely 2 的 query 谓词方向是 input.pred(tree):点在哪些面里 → 'within'
            hits = tree.query(poly.representative_point(), predicate="within")
            faces_hit = [cand[k] for k in hits]
            if not faces_hit:
                miss.append(idx)
            else:
                into[idx] = min(faces_hit, key=lambda f: f.polygon.area).id

    _attach([(i, b.polygon) for i, b in enumerate(site.buildings)],
            g.building_face, g.unassigned_buildings)
    _attach([(i, k.polygon) for i, k in enumerate(site.blocks)],
            g.block_face, g.unassigned_blocks)
    for idx, fid in g.building_face.items():
        g.faces[fid].buildings.append(idx)
    for idx, fid in g.block_face.items():
        g.faces[fid].blocks.append(idx)

    # 10) 体检
    n_dangling = sum(1 for n in g.nodes if n.degree == 1)
    if n_dangling:
        g.issues.append(("dangling_ends",
                         f"{n_dangling} 个端头节点(死胡同/路网边界),面环游在此折返"))
    if g.unassigned_buildings:
        g.issues.append(("buildings_outside_faces",
                         f"{len(g.unassigned_buildings)} 栋建筑在路网圈出的街区之外"
                         "(路网边界不闭合处属正常)"))
    if g.unassigned_blocks:
        g.issues.append(("blocks_outside_faces",
                         f"{len(g.unassigned_blocks)} 块地块在街区面之外"))
    if g.n_crossing_splits:
        g.issues.append(("crossings_planarized",
                         f"{g.n_crossing_splits} 处道路交叉按平面化切开(桥隧未分层)"))
    errs = g.invariant_check()
    if errs:
        g.issues.append(("invariant_failed", "; ".join(errs[:3])))
    return g


# ---------------------------------------------------------------------------
# 汇总(供 CLI / 报告)
# ---------------------------------------------------------------------------

def format_summary(g: SiteGraph) -> str:
    """graph 摘要的人读版。"""
    s = g.summarize()
    lines = [f"场地 graph(半边结构,吸附 {s['snap_tol']:.1f} m):"
             f" 节点 {s['nodes']}(端头 {s['dangling_nodes']})"
             f"  边 {s['edges']}(自环 {s['self_loops']})"
             f"  半边 {s['halfedges']}"]
    lines.append(f"面:街区 {s['faces_bounded']}  外部 {s['faces_outer']}"
                 f"  连通分量 {s['components']}  交叉切分 {s['crossing_splits']}")
    lines.append(f"街区面积合计 {s['face_area_m2']:.0f} m²"
                 + (f",面口径建筑覆盖率 {s['coverage_faces'] * 100:.1f}%"
                    if s["coverage_faces"] else ""))
    lines.append(f"挂接:建筑 {s['buildings_assigned']}/{s['buildings_total']}"
                 f"  地块 {s['blocks_assigned']}/{s['blocks_total']}")
    top = sorted((g.face_stats(f.id) for f in g.faces if not f.is_outer),
                 key=lambda st: -(st["coverage"] or 0))[:3]
    if top and top[0]["coverage"]:
        rows = ", ".join(f"面{t['face_id']}"
                         f" {t['coverage'] * 100:.0f}%/{t['n_buildings']}栋" for t in top)
        lines.append(f"覆盖率最高的面: {rows}")
    if s["issues"]:
        lines.append("提示:")
        for code, n in s["issues"].items():
            lines.append(f"    {code} ×{n}")
    return "\n".join(lines)
