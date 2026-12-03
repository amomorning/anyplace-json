# -*- coding: utf-8 -*-
"""ANY Place `*.archijson` 导出文件的读入器(协议 → 几何)。

数据来源:ANYPlace(基于 ArchiWeb 的 Vue2 网页应用)从 OpenStreetMap 拉取
buildings / highways,生成三维场地模型后导出 `any-place-output.archijson`。
文件里存的是 archiweb-core 几何对象的 toJSON() 快照:

- `Prism`(建筑、地块):拉伸体,height = 米,segments 是嵌套的闭合环;
- `Segments`(道路):折线中心线,无宽度,closed=False。

只依赖 shapely。导出端的关键语义在本文件一一复刻:

- `convert_to_xy`  ← src/index.js 的 convertToXY(geolib 3.3.4 口径)
- `split_concat_rings` ← JSTS Polygon.getCoordinates()(外环 + 内环拼接)
- `_matrix_affine` ← THREE.Matrix4 列主序(用户在场景里移动/缩放过的对象)

坐标系:米;原点 = 用户点击的中心点;+x 东、+y 北、z 向上。
新版导出在 properties.CENTER 携带中心点经纬度(直取);旧版没有,
用 `georeference()` 与 .geojson 导出配对恢复。
"""

from __future__ import annotations

import json
import math
import uuid as _uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Optional, Sequence, Union

from shapely.geometry import LineString, Point, Polygon

# ---------------------------------------------------------------------------
# 导出端常量(与 anyplace src/index.js 逐一对应)
# ---------------------------------------------------------------------------

EARTH_RADIUS = 6378137.0        # geolib 3.3.4 constants.earthRadius(不是平均半径!)
LEVEL_HEIGHT = 3.3              # anyplace LEVEL_HEIGHT(米/层)
RANDOM_HEIGHT_MIN = 10.0        # Math.random() * (30 - 10) + 10
RANDOM_HEIGHT_MAX = 30.0

COLOR_HAS_HEIGHT = 16777215     # 0xFFFFFF,tags.height 命中
COLOR_LEVELS = 3368601          # 0x336699,building:levels 命中
COLOR_RANDOM = 10040098         # 0x993322,两者皆无 → 随机高度

BLOCK_HEIGHT = 1.0              # 地块 Prism 恒为 1
BLOCK_Z = -1.0                  # 地块 position.z 恒为 -1(铺在地面上方 0~ -1)
BUFFER_DISTANCE_DEFAULT = 2.5   # SideTools.bufferDistance 默认值(UI 滑条 0.6~4)

EXPORT_NAME = "ANY Place (source: OpenStreetMap) ArchiJSON Output"


# ---------------------------------------------------------------------------
# geolib 3.3.4 对账(getDistance / getRhumbLineBearing / convertToXY)
# ---------------------------------------------------------------------------

def _robust_acos(v: float) -> float:
    """geolib robustAcos:夹到 [-1, 1]。"""
    return min(1.0, max(-1.0, v))


def geolib_get_distance(lat1: float, lon1: float, lat2: float, lon2: float) -> int:
    """geolib 3.3.4 getDistance(accuracy=1):球面余弦定理,R=6378137,**取整到整米**。

    整米取整是 archijson 顶点位置误差(≤0.5 m 径向)的直接来源。
    """
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dl = math.radians(lon1) - math.radians(lon2)
    d = math.acos(_robust_acos(math.sin(p2) * math.sin(p1)
                               + math.cos(p2) * math.cos(p1) * math.cos(dl))) * EARTH_RADIUS
    return round(d)


def geolib_get_rhumb_line_bearing(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """geolib 3.3.4 getRhumbLineBearing:atan2(Δλ, ΔΨ),度,[0, 360)。"""
    dlon = math.radians(lon2) - math.radians(lon1)
    dpsi = math.log(math.tan(math.radians(lat2) / 2 + math.pi / 4)
                    / math.tan(math.radians(lat1) / 2 + math.pi / 4))
    if abs(dlon) > math.pi:
        dlon = -(math.pi * 2 - dlon) if dlon > 0 else math.pi * 2 + dlon
    return math.degrees(math.atan2(dlon, dpsi)) % 360


def convert_to_xy(center: Sequence[float], lat: float, lon: float) -> tuple[float, float]:
    """复刻 anyplace `convertToXY`:x = d·sin(bearing),y = d·cos(bearing)。

    单位米;原点 = center(点击点);+x 东、+y 北。d 与 bearing 用 geolib 口径。
    """
    d = geolib_get_distance(center[0], center[1], lat, lon)
    b = geolib_get_rhumb_line_bearing(center[0], center[1], lat, lon)
    br = math.radians(b)
    return d * math.sin(br), d * math.cos(br)


def invert_convert_to_xy(center: Sequence[float], x: float, y: float,
                         iterations: int = 6) -> tuple[float, float]:
    """`convert_to_xy` 的精确反演:由本地坐标 (x, y) 反求 (lat, lon)。

    导出坐标满足两个条件:x = round(D)·sin(b),y = round(D)·cos(b),即
    半径是**整数**(hypot = round(D))且方位角 b = atan2(x, y)。所以对两个未知数
    (φ, λ) 联立两条方程,用**解析雅可比**牛顿迭代(距离函数被取整成分段常数,
    有限差分会退化,必须用未取整的球面距离解析导数):

      F1 = 球面大圆距离(c→v) − round(hypot(x,y))
      F2 = 恒向线方位角(c→v) − atan2(x,y)

    任意输入 (x,y) 会先吸到最近的整数半径圆(≤0.5 m 径向差);对导出坐标本身
    (本来就是图像点)反演是精确的。用于地理配对(恢复中心点)和导出带经纬度的
    GeoJSON。
    """
    lat1, lon1 = math.radians(center[0]), math.radians(center[1])
    d_target = float(round(math.hypot(x, y)))  # 半径必是整数(导出端取整),任意输入吸到最近圆
    if d_target < 1e-9:
        return float(center[0]), float(center[1])
    b_target = math.atan2(x, y)  # x 东、y 北 → 罗盘方位角(弧度)

    # 初值:等距圆柱投影
    lat = lat1 + d_target * math.cos(b_target) / EARTH_RADIUS
    lon = lon1 + d_target * math.sin(b_target) / (EARTH_RADIUS * max(math.cos(lat1), 1e-9))

    for _ in range(iterations):
        sin1, cos1 = math.sin(lat1), math.cos(lat1)
        sin2, cos2 = math.sin(lat), math.cos(lat)
        dl = lon - lon1
        f = _robust_acos(sin1 * sin2 + cos1 * cos2 * math.cos(dl))
        root = math.sqrt(max(1.0 - f * f, 1e-12))
        D = math.acos(f)  # 弧度(乘 EARTH_RADIUS 才是米)

        dpsi = math.log(math.tan(lat / 2 + math.pi / 4)
                        / math.tan(lat1 / 2 + math.pi / 4))
        denom = dl * dl + dpsi * dpsi
        if denom < 1e-18:
            break  # 基本在原点:初值已足够
        brg = math.atan2(dl, dpsi)

        # 残差
        F1 = D - d_target / EARTH_RADIUS
        F2 = (brg - b_target + math.pi) % (2 * math.pi) - math.pi
        if abs(F1) < 1e-13 and abs(F2) < 1e-13:
            break

        # 解析雅可比 J = [[a, b], [c, e]]
        a = -(sin1 * cos2 - cos1 * sin2 * math.cos(dl)) / root
        b_ = cos1 * cos2 * math.sin(dl) / root
        c_ = -dl / (denom * max(math.cos(lat), 1e-9))
        e_ = dpsi / denom
        det = a * e_ - b_ * c_
        if abs(det) < 1e-14:
            break
        dlat = (b_ * F2 - e_ * F1) / det
        dlon = (c_ * F1 - a * F2) / det
        # 阻尼:方位角残差接近 π 时防绕远
        lat += max(-0.5, min(0.5, dlat))
        lon += max(-0.5, min(0.5, dlon))
    return math.degrees(lat), math.degrees(lon)


# ---------------------------------------------------------------------------
# 协议层:THREE.Matrix4 列主序 + 环切分
# ---------------------------------------------------------------------------

def _matrix_affine(matrix: Optional[Sequence[float]]) -> tuple[float, float, float, float, float, float]:
    """THREE.Matrix4 列主序 16 元素 → shapely 2D 仿射 (a, b, c, d, e, f)。

    世界坐标 = M · 局部坐标;x' = e0·x + e4·y + e12,y' = e1·x + e5·y + e13。
    用户在场景里移动/缩放/旋转过的对象,矩阵携带这些编辑。
    """
    if not matrix or len(matrix) < 16:
        return (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
    return (matrix[0], matrix[1], matrix[4], matrix[5], matrix[12], matrix[13])


def _apply_affine(aff, pts: Iterable[Sequence[float]]) -> list[tuple[float, float]]:
    a, b, c, d, e, f = aff
    return [(a * x + c * y + e, b * x + d * y + f) for x, y in pts]


def split_concat_rings(pts: Sequence[tuple[float, float]]) -> list[list[tuple[float, float]]]:
    """把"多环拼接"坐标串切成若干闭合环。

    JSTS `Polygon.getCoordinates()` 把外环与每个内环**首尾相接**地拼成一个数组
    (每环自闭合,首点 == 末点)。anyplace 的地块导出走的就是这条路,一个
    Segments 里可能藏着 外环+洞。扫描规则:从当前起点 s 找最小的 i ≥ s+2 使
    pts[i] == pts[s],则 pts[s..i] 是一个环,下一个环从 i+1 开始。
    没有拼接(普通单环、首尾重复)时返回单环。
    """
    rings: list[list[tuple[float, float]]] = []
    n = len(pts)
    s = 0
    while s < n - 2:
        found = None
        for i in range(s + 2, n):
            if pts[i] == pts[s]:
                found = i
                break
        if found is None:
            # 开环:到头也没闭合
            rings.append(list(pts[s:]))
            break
        rings.append(list(pts[s:found + 1]))
        s = found + 1
    return rings


def _ring_polygon(ring: Sequence[tuple[float, float]]) -> Optional[Polygon]:
    """闭合环 → shapely Polygon;去掉首尾重复点,退化返回 None。"""
    if len(ring) >= 3 and ring[0] == ring[-1]:
        ring = ring[:-1]
    if len(ring) < 3:
        return None
    poly = Polygon(ring)
    if not poly.is_valid:
        poly = poly.buffer(0)
        if poly.is_empty or poly.geom_type != "Polygon":
            return None
    return poly


# ---------------------------------------------------------------------------
# 数据模型
# ---------------------------------------------------------------------------

@dataclass
class Issue:
    code: str
    level: str            # 'error' | 'warning' | 'info'
    detail: str = ""
    element_index: Optional[int] = None


@dataclass
class Building:
    """建筑(Prism,type=building)。世界坐标系,米。"""
    polygon: Polygon
    height_m: float
    rule: str                       # 'height' | 'levels' | 'random'(tags 推得的规则)
    levels: Optional[float]         # 仅 levels 规则:tags.building:levels(整数层)
    color: Optional[int]
    tags: dict
    name: Optional[str]
    footprint_area_m2: float
    uuid: str = ""
    element_index: int = -1
    tag_height_m: Optional[float] = None   # tags.height 或 levels×3.3(导出时的值)
    osm_type: Optional[str] = None         # properties.osm.type('way'/'relation');旧导出无
    osm_id: Optional[int] = None           # properties.osm.id
    height_source: Optional[str] = None    # 'user'/'osm'/'estimated';旧导出 None → 走启发式

    @property
    def floors(self) -> float:
        """层数:levels 规则给精确值;其余按 LEVEL_HEIGHT=3.3 估。"""
        if self.rule == "levels" and self.levels:
            return float(self.levels)
        return max(1.0, round(self.height_m / LEVEL_HEIGHT))

    @property
    def gfa_m2(self) -> float:
        """建筑面积估算 = 层数 × 占地。levels 规则是精确口径,其余是估计。"""
        return self.floors * self.footprint_area_m2


@dataclass
class Road:
    """道路(Segments,type=road):**中心线**,数据里没有宽度(tags.width 透传)。"""
    line: LineString
    highway: str                    # OSM highway 类别(service/primary/footway/…)
    tags: dict
    name: Optional[str]
    length_m: float
    uuid: str = ""
    element_index: int = -1
    osm_type: Optional[str] = None         # properties.osm.type('way');旧导出无
    osm_id: Optional[int] = None


@dataclass
class Block:
    """地块(Prism,type=block):可见道路 polygonize 后按 bufferDistance 内缩的街区块。"""
    polygon: Polygon
    area_m2: float
    uuid: str = ""
    element_index: int = -1
    osm_type: Optional[str] = None         # 地块是生成物,导出端不写 osm;字段留作统一
    osm_id: Optional[int] = None


@dataclass
class Site:
    """一次导出的完整场地。坐标全部是世界系(米,原点=点击中心,+x 东 +y 北)。"""
    properties: dict = field(default_factory=dict)
    buildings: list[Building] = field(default_factory=list)
    roads: list[Road] = field(default_factory=list)
    blocks: list[Block] = field(default_factory=list)
    other_elements: list[dict] = field(default_factory=list)
    issues: list[Issue] = field(default_factory=list)
    raw: dict = field(default_factory=dict)
    center: Optional[tuple[float, float]] = None   # (lat, lon);见 _parse_center
    bbox_ring: Optional[Polygon] = None            # 图框环(properties.type='bbox'),外部边界

    @property
    def bounds(self):
        """全部几何的外接框(shapely geometry),空场景返回 None。"""
        geoms = [b.polygon for b in self.buildings if not b.polygon.is_empty]
        geoms += [r.line for r in self.roads if not r.line.is_empty]
        geoms += [k.polygon for k in self.blocks if not k.polygon.is_empty]
        if not geoms:
            return None
        from shapely.ops import unary_union
        return unary_union([g.envelope for g in geoms]).envelope

    def issue_codes(self, level: Optional[str] = None) -> dict[str, int]:
        codes: dict[str, int] = {}
        for iss in self.issues:
            if level and iss.level != level:
                continue
            codes[iss.code] = codes.get(iss.code, 0) + 1
        return codes


# ---------------------------------------------------------------------------
# 读入
# ---------------------------------------------------------------------------

def read_archijson(src: Union[str, Path, dict]) -> dict:
    """接受路径(str/Path)/ JSON 字符串 / dict,返回顶层 dict。"""
    if isinstance(src, dict):
        return src
    p = Path(src)
    if p.exists():
        return json.loads(p.read_text(encoding="utf-8"))
    return json.loads(str(src))


def _element_points(el: dict) -> list[tuple[float, float]]:
    """Segments/Prism.segments 的 coordinates → 世界系点串。

    坐标原点在导出端有两个时代变体,同一公式统一覆盖:

    - RAW(旧 archiweb-core):coordinates 就是世界坐标,position == 质心;
    - CENTERED(0.3.20 起):coordinates 以质心为原点,世界 = position + 坐标。

    世界 = position + M线性 · (coord − mean(coord)):

    - RAW 未移动 → position 抵掉质心,回到世界坐标;
    - CENTERED 未移动 → mean ≈ 0,position + 坐标;
    - 在场景里被移动过的对象两种变体都正确(移动只改 position/matrix)。

    M线性取 matrix 的 2x2 部分(列主序 e0,e1,e4,e5),用户旋转/缩放过的对象生效;
    平移分量不用矩阵(以 position 字段为准),避免双重平移。
    """
    coords = el.get("coordinates") if "coordinates" in el else (el.get("segments") or {}).get("coordinates")
    size = el.get("size") or (el.get("segments") or {}).get("size") or 3
    if coords is None:
        return []
    n = len(coords) // size
    if n == 0:
        return []
    local = [(coords[i * size], coords[i * size + 1]) for i in range(n)]
    cx = sum(p[0] for p in local) / n
    cy = sum(p[1] for p in local) / n
    pos = el.get("position") or {}
    px = float(pos.get("x", 0.0))
    py = float(pos.get("y", 0.0))
    matrix = el.get("matrix") or []
    a = matrix[0] if len(matrix) >= 16 else 1.0
    b = matrix[1] if len(matrix) >= 16 else 0.0
    c = matrix[4] if len(matrix) >= 16 else 0.0
    d = matrix[5] if len(matrix) >= 16 else 1.0
    return [(px + a * (x - cx) + c * (y - cy), py + b * (x - cx) + d * (y - cy))
            for x, y in local]


def _height_rule(tags: dict) -> tuple[str, Optional[float]]:
    """导出端 getBuildingHeight 的读端复刻:按 tags 判定规则。"""
    rule, tag_h, _ = _height_rule3(tags)
    return rule, tag_h


def _height_rule3(tags: dict) -> tuple[str, Optional[float], Optional[float]]:
    """(规则, 标签推得的高度, 精确层数)。JS parseInt 口径:层数取整。"""
    h = tags.get("height")
    if h not in (None, "", "0"):
        try:
            return "height", float(h), None
        except (TypeError, ValueError):
            pass
    lv = tags.get("building:levels")
    if lv not in (None, ""):
        try:
            levels = float(int(str(lv)))
            return "levels", levels * LEVEL_HEIGHT, levels
        except (TypeError, ValueError):
            pass
    return "random", None, None


def repair_mojibake(s: str) -> Optional[str]:
    """修复“GBK 字节被按 UTF-8 读入”的中文名(Windows ANSI 另存的文件)。

    例如 '̫ƽ·' ← '太平路' 的 GBK 字节(CC AB C6 BD C2 B7)恰好也是合法
    UTF-8,静默解码成乱码。修复 = 按 UTF-8 编回字节、按 GBK 解码,无损可逆。

    触发条件保守(正确名字含 · / 纯英文名不触发):串内无基本 CJK、但含乱码
    区字符(U+0080–U+036F),且按 GBK 解回后出现基本 CJK。方向不能反:
    对正确中文走 UTF-8→GBK 解码会得到另一种看似合法的乱码。
    """
    if not s or any(0x4E00 <= ord(c) <= 0x9FFF for c in s):
        return None
    if not any(0x80 <= ord(c) <= 0x36F for c in s):
        return None
    try:
        fixed = s.encode('utf-8').decode('gbk')
    except (UnicodeEncodeError, UnicodeDecodeError):
        return None
    if fixed == s or not any(0x4E00 <= ord(c) <= 0x9FFF for c in fixed):
        return None
    return fixed


def _parse_center(props: dict) -> Optional[tuple[float, float]]:
    """properties.CENTER 直取中心点经纬度(新版导出写入;旧版无 → None)。

    接受 {"lat": .., "lon": ..} / {"latitude": .., "longitude": ..} /
    [lat, lon]。
    """
    c = props.get("CENTER") or props.get("center")
    if isinstance(c, dict):
        lat = c.get("lat", c.get("latitude"))
        lon = c.get("lon", c.get("lng", c.get("longitude")))
        if lat is not None and lon is not None:
            return (float(lat), float(lon))
    elif isinstance(c, (list, tuple)) and len(c) == 2:
        return (float(c[0]), float(c[1]))
    return None


def _parse_osm(props: dict) -> tuple[Optional[str], Optional[int]]:
    """properties.osm → (type, id)。新版导出写 {type:'way'|'relation', id};旧版无 → (None, None)。"""
    o = props.get("osm")
    if not isinstance(o, dict):
        return (None, None)
    osm_type = str(o["type"]) if o.get("type") else None
    try:
        osm_id = int(o["id"])
    except (KeyError, TypeError, ValueError):
        osm_id = None
    return (osm_type, osm_id)


def _parse_height_source(props: dict) -> Optional[str]:
    """properties.heightSource → 'user'/'osm'/'estimated';旧导出无此字段 → None。

    'user' = 用户在前端定过高;'osm' = tags 定高;'estimated' = 无标签按 OSM id
    播种的确定性预估。有了显式标记,height_edited 启发式只在旧导出(无标记)上运行。
    """
    hs = props.get("heightSource") or props.get("height_source")
    if isinstance(hs, str) and hs.strip():
        return hs.strip().lower()
    return None


def _parse_element(el: dict, idx: int, site: Site) -> None:
    if isinstance(el, str):
        el = json.loads(el)
    etype = el.get("type")
    props = el.get("properties") or {}
    ptype = props.get("type")
    uuid_s = el.get("uuid") or ""
    pts = _element_points(el)

    if ptype == "bbox":
        # 图框环:场地外部边界(4 角,首尾可不重复)。graph 拿它闭合边界街区。
        rings = split_concat_rings(pts)
        poly = next((p for p in (_ring_polygon(r) for r in rings) if p is not None), None)
        if poly is None:
            site.issues.append(Issue("degenerate_ring", "warning",
                                     f"bbox #{idx} 环顶点不足,忽略", idx))
        else:
            site.bbox_ring = poly
        return

    if etype not in ("Prism", "Segments") or ptype not in ("building", "block", "road"):
        site.other_elements.append(el)
        site.issues.append(Issue("unknown_element_type", "warning",
                                 f"type={etype!r} properties.type={ptype!r}", idx))
        return

    rings = split_concat_rings(pts)
    polys = [p for p in (_ring_polygon(r) for r in rings) if p is not None]
    osm_type, osm_id = _parse_osm(props)
    height_source = _parse_height_source(props) if ptype == "building" else None

    if ptype in ("building", "block"):
        if not rings or len(rings[0]) < 4 or not polys:
            site.issues.append(Issue("degenerate_ring", "warning",
                                     f"{ptype} #{idx} 顶点不足(<3)", idx))
            empty = Polygon()
            if ptype == "building":
                tags0 = props.get("tags") or {}
                rule0, _, lv0 = _height_rule3(tags0)
                site.buildings.append(Building(empty, 0.0, rule0, lv0,
                                               props.get("color"), tags0,
                                               tags0.get("name"), 0.0,
                                               uuid_s, idx))
            else:
                site.blocks.append(Block(empty, 0.0, uuid_s, idx))
            return
        if len(rings) > 1:
            site.issues.append(Issue("hole_concatenated", "info",
                                     f"{ptype} #{idx} 单条 Segments 内含 {len(rings)} 个环(外环+洞),已切分", idx))
        # 洞:其余环落在外环内的算 interior
        shell, holes = polys[0], []
        for p in polys[1:]:
            if shell.contains(p.representative_point()):
                holes.append(p.exterior)
        poly = Polygon(shell.exterior.coords, holes) if holes else shell

        if ptype == "building":
            tags = props.get("tags") or {}
            rule, tag_h, lv = _height_rule3(tags)
            height = float(el.get("height", 0.0))
            if not height:
                height = (el.get("matrix") or [0] * 16)[10]
            if (rule != "random" and tag_h is not None and abs(height - tag_h) > 1.0
                    and height_source is None):
                # 启发式只给旧导出用:新导出带 heightSource,来源是显式的,不猜
                site.issues.append(Issue("height_edited", "info",
                                         f"building #{idx} 高度被人工定义过:{tag_h} → {height}(以元素值为准)", idx))
            site.buildings.append(Building(
                poly, height, rule, lv,
                props.get("color"), tags, tags.get("name"),
                poly.area, uuid_s, idx, tag_h, osm_type, osm_id, height_source))
        else:
            site.blocks.append(Block(poly, poly.area, uuid_s, idx, osm_type, osm_id))
        return

    # road:Segments,中心线
    if len(pts) < 2:
        site.issues.append(Issue("degenerate_ring", "warning", f"road #{idx} 顶点不足(<2)", idx))
        line = LineString()
    else:
        line = LineString(pts)
    tags = props.get("tags") or {}
    site.roads.append(Road(line, tags.get("highway", "?"), tags, tags.get("name"),
                           line.length, uuid_s, idx, osm_type, osm_id))


def load_site(src: Union[str, Path, dict]) -> Site:
    """读入 any-place-output.archijson,返回 Site(世界系几何,单位米)。"""
    data = read_archijson(src)
    site = Site(properties=dict(data.get("properties") or {}), raw=data)

    if site.properties.get("NAME") != EXPORT_NAME:
        site.issues.append(Issue("not_anyplace_export", "warning",
                                 f"properties.NAME={site.properties.get('NAME')!r} 不是 ANYPlace 导出"
                                 "(仍按 archijson 协议解析)"))
    elements = data.get("geometryElements")
    if not isinstance(elements, list):
        site.issues.append(Issue("missing_geometry_elements", "error",
                                 "顶层没有 geometryElements 数组"))
        elements = []

    for idx, el in enumerate(elements):
        try:
            _parse_element(el, idx, site)
        except Exception as exc:  # 单个坏元素不拖垮整个文件
            site.issues.append(Issue("element_parse_failed", "warning",
                                     f"#{idx}: {exc}", idx))

    site.center = _parse_center(site.properties)
    if site.center is not None:
        site.issues.append(Issue("center_from_export", "info",
                                 "properties.CENTER 携带中心点经纬度,无需地理配对"))
    else:
        site.issues.append(Issue("no_georeference", "info",
                                 "archijson 未携带中心点经纬度;需要 WGS84 时用 georeference() "
                                 "与 .geojson 导出配对,或用 invert_convert_to_xy()"))
    if site.bbox_ring is not None:
        site.issues.append(Issue("bbox_ring", "info",
                                 "文件含图框环(properties.type='bbox'),"
                                 "build_site_graph 会并入作外部边界"))

    # Windows ANSI(GBK)另存的文件:GBK 字节常恰好也是合法 UTF-8,中文
    # 名被静默读成乱码 —— 无损修复 name,tags 原样保留
    fixed_names, example = 0, None
    for rec in site.buildings + site.roads:
        if rec.name:
            fixed = repair_mojibake(rec.name)
            if fixed:
                example = example or (rec.name, fixed)
                rec.name = fixed
                fixed_names += 1
    if fixed_names:
        site.issues.append(Issue("gbk_name_mojibake", "warning",
                                 f"{fixed_names} 个 name 是 GBK 字节被按 UTF-8 读入的乱码,"
                                 f"已无损修复(如 {example[0]!r} → {example[1]!r});"
                                 "tags 原样保留;根治请把文件另存为 UTF-8"))

    n_random = sum(1 for b in site.buildings if b.rule == "random")
    if n_random:
        site.issues.append(Issue("random_heights", "warning",
                                 f"{n_random} 栋建筑无 height/levels 标签,高度按 "
                                 f"[{RANDOM_HEIGHT_MIN},{RANDOM_HEIGHT_MAX}) 米预估(尚未在前端定高);"
                                 "要精确高度可在前端改高后重新导出,或在生成设计里自行指定"))
    return site


# ---------------------------------------------------------------------------
# Overpass .geojson 导出(其实是 Overpass JSON,不是 RFC 7946)
# ---------------------------------------------------------------------------

def load_overpass(src: Union[str, Path, dict]) -> dict:
    """读入 any-place-output.geojson(Overpass JSON),分拣 ways / nodes。

    兼容新旧两种导出:旧版查询带 `>;` 递归,elements 里混着 node;
    新版瘦身查询只有 way。
    """
    data = read_archijson(src) if not isinstance(src, dict) else src
    elements = data.get("elements") or []
    ways = [e for e in elements if e.get("type") == "way"]
    nodes = [e for e in elements if e.get("type") == "node"]
    return {"ways": ways, "nodes": nodes, "raw": data}


def _way_vertices(way: dict) -> list[tuple[float, float]]:
    return [(g["lon"], g["lat"]) for g in way.get("geometry") or []]


def georeference(site: Site, overpass: Union[str, Path, dict],
                 name_weight: float = 10.0,
                 thresholds: Sequence[float] = (25.0, 5.0, 2.0)) -> dict:
    """与 .geojson(Overpass JSON)配对,恢复 archijson 的中心点经纬度。

    原理:两份导出来自同一次 OSM 拉取,建筑轮廓一一对应;archijson 的坐标
    是 Overpass 经纬度经 `convert_to_xy(中心点)` 的投影 —— 换一个投影中心
    只造成近似平移(站点尺度 ≤2 km 时二阶误差远小于整米量化)。所以:

    1. 用 OSM 顶点均值 c₀ 当临时中心投影 OSM 建筑;
    2. 与 archijson 建筑按质心贪心配对(同名优先);
    3. 最小二乘求平移 t,迭代收紧匹配半径;
    4. 反演 c₀ − t 处的经纬度,即用户当初点击的中心点。

    返回 dict:center=(lat, lon) / rms_m(配对残差均方根)/ matched / n_osm /
    translation=(tx, ty) / residuals / source(“export”=properties.CENTER 直取,
    “paired”=形状配对反演)。
    """
    if site.center is not None:
        return {"center": site.center, "rms_m": 0.0, "matched": 0, "n_osm": 0,
                "translation": None, "residuals": [], "source": "export"}
    op = load_overpass(overpass)
    osm_bld = [w for w in op["ways"] if (w.get("tags") or {}).get("building")]
    site_bld = [b for b in site.buildings if not b.polygon.is_empty and b.footprint_area_m2 > 1.0]
    if not osm_bld or not site_bld:
        return {"center": None, "rms_m": None, "matched": 0,
                "n_osm": len(osm_bld), "translation": None, "residuals": []}

    # c₀:OSM 建筑顶点均值
    all_v = [v for w in osm_bld for v in _way_vertices(w)]
    c0 = (sum(v[1] for v in all_v) / len(all_v), sum(v[0] for v in all_v) / len(all_v))
    proj = {}
    for i, w in enumerate(osm_bld):
        vs = [convert_to_xy(c0, lat, lon) for lon, lat in _way_vertices(w)]
        poly = _ring_polygon(vs)
        proj[i] = poly if poly is not None else None
    osm_pt = [proj[i].centroid if proj[i] is not None else None for i in range(len(osm_bld))]
    site_pt = [b.polygon.centroid for b in site_bld]
    osm_name = [(w.get("tags") or {}).get("name") for w in osm_bld]
    site_name = [b.name for b in site_bld]

    def match(threshold: float, shift: tuple[float, float]) -> list[tuple[int, int]]:
        pairs: list[tuple[float, int, int]] = []
        for si, sp in enumerate(site_pt):
            for oi, op_pt in enumerate(osm_pt):
                if op_pt is None:
                    continue
                d = sp.distance(Point(op_pt.x + shift[0], op_pt.y + shift[1]))
                if d > threshold:
                    continue
                # 同名建筑给负距离(强优先),否则按几何距离
                bonus = -name_weight * threshold if (site_name[si] and site_name[si] == osm_name[oi]) else 0.0
                pairs.append((d + bonus, si, oi))
        pairs.sort()
        used_s, used_o, out = set(), set(), []
        for _, si, oi in pairs:
            if si in used_s or oi in used_o:
                continue
            used_s.add(si)
            used_o.add(oi)
            out.append((si, oi))
        return out

    def lsq_shift(pairs_: list[tuple[int, int]]) -> tuple[float, float]:
        dxs = [site_pt[si].x - osm_pt[oi].x for si, oi in pairs_]
        dys = [site_pt[si].y - osm_pt[oi].y for si, oi in pairs_]
        return (sum(dxs) / len(dxs), sum(dys) / len(dys))

    # 初始平移:两组质心均值之差(先验未知时先把两团点云对到一起)
    sx = sum(p.x for p in site_pt) / len(site_pt)
    sy = sum(p.y for p in site_pt) / len(site_pt)
    ox = sum(p.x for p in osm_pt if p is not None) / max(1, sum(1 for p in osm_pt if p is not None))
    oy = sum(p.y for p in osm_pt if p is not None) / max(1, sum(1 for p in osm_pt if p is not None))
    shift = (sx - ox, sy - oy)
    pairs: list[tuple[int, int]] = []
    residuals: list[tuple[float, float]] = []
    for th in thresholds:
        pairs = match(th, shift)
        if not pairs:
            break
        shift = lsq_shift(pairs)
    if pairs:
        residuals = [(site_pt[si].x - (osm_pt[oi].x + shift[0]),
                      site_pt[si].y - (osm_pt[oi].y + shift[1])) for si, oi in pairs]
    if not residuals:
        return {"center": None, "rms_m": None, "matched": 0,
                "n_osm": len(osm_bld), "translation": None, "residuals": []}

    rms = math.sqrt(sum(r[0] ** 2 + r[1] ** 2 for r in residuals) / len(residuals))
    # shift = P(点击点; c₀) 的负数,见上;中心 = c₀ 处沿 (−shift) 走到的那点
    center = invert_convert_to_xy(c0, -shift[0], -shift[1])
    return {"center": center, "rms_m": rms, "matched": len(pairs), "n_osm": len(osm_bld),
            "translation": shift, "residuals": residuals, "source": "paired"}


def local_to_lonlat(center: Sequence[float], x: float, y: float) -> tuple[float, float]:
    """本地米坐标 → (lat, lon):地理配对有了中心点后导出带经纬度 GeoJSON 用。"""
    return invert_convert_to_xy(center, x, y)


# ---------------------------------------------------------------------------
# 摘要(供 CLI / report 复用)
# ---------------------------------------------------------------------------

def summarize(site: Site) -> dict:
    """把 Site 压成一张摘要表(全部数字单位:米/平方米)。"""
    blds = site.buildings
    roads = site.roads
    blocks = site.blocks
    rule_n = {r: sum(1 for b in blds if b.rule == r) for r in ("height", "levels", "random")}
    hs_n = {k: sum(1 for b in blds if b.height_source == k)
            for k in ("user", "osm", "estimated")}
    hs_n["unmarked"] = sum(1 for b in blds if b.height_source is None)
    footprint = sum(b.footprint_area_m2 for b in blds)
    by_hw: dict[str, float] = {}
    for r in roads:
        by_hw[r.highway] = by_hw.get(r.highway, 0.0) + r.length_m
    heights = [b.height_m for b in blds if b.footprint_area_m2 > 0]
    gfa = sum(b.gfa_m2 for b in blds)
    block_area = sum(k.area_m2 for k in blocks)
    return {
        "properties": site.properties,
        "counts": {"buildings": len(blds), "roads": len(roads), "blocks": len(blocks),
                   "other": len(site.other_elements)},
        "height_rule": rule_n,
        "height_source": hs_n,
        "has_bbox_ring": site.bbox_ring is not None,
        "has_center": site.center is not None,
        "heights_m": {"min": min(heights) if heights else None,
                      "max": max(heights) if heights else None},
        "footprint_area_m2": footprint,
        "gfa_est_m2": gfa,
        "block_area_m2": block_area,
        "coverage": footprint / block_area if block_area else None,
        "road_length_m": sum(r.length_m for r in roads),
        "road_length_by_class_m": dict(sorted(by_hw.items(), key=lambda kv: -kv[1])),
        "issues": site.issue_codes(),
    }


# ---------------------------------------------------------------------------
# 通用几何回写:shapely → archijson 元素(生成设计写回 ANYPlace / ArchiWeb)
# ---------------------------------------------------------------------------

_COLOR_BY_RULE = {"height": COLOR_HAS_HEIGHT, "levels": COLOR_LEVELS,
                  "random": COLOR_RANDOM}


def element_from_polygon(poly: Polygon, height_m: float,
                         tags: Optional[dict] = None,
                         ptype: str = "building",
                         uuid_s: Optional[str] = None,
                         osm: Optional[dict] = None,
                         height_source: Optional[str] = None) -> dict:
    """shapely Polygon(世界系米)+ 高度 → Prism 元素(RAW 变体)。

    与读入端同一套约定:环首尾重复、coordinates 世界坐标、position = 坐标
    均值、matrix 列主序 e10 = 高度。生成的新体量 dump 回 archijson 后,
    ANYPlace / ArchiWeb 场景可以直接打开。osm 传 {type,id} 写入
    properties.osm;height_source 传 'user'(生成体量默认已是设计定义)写入
    properties.heightSource。
    """
    ring = list(poly.exterior.coords)
    if ring[0] != ring[-1]:
        ring.append(ring[0])
    flat: list[float] = []
    for x, y in ring:
        flat += [float(x), float(y), 0.0]
    n = len(flat) // 3
    cx = sum(flat[i * 3] for i in range(n)) / n
    cy = sum(flat[i * 3 + 1] for i in range(n)) / n
    tags = dict(tags or {})
    uuid_s = uuid_s or str(_uuid.uuid4()).upper()
    meta = {"protocol": "archijson", "version": 0.1, "type": "Geometry"}
    props = {"showEdge": True, "height": float(height_m),
             "color": _COLOR_BY_RULE[_height_rule(tags)[0]],
             "tags": tags, "type": ptype}
    if osm:
        props["osm"] = dict(osm)
    if height_source:
        props["heightSource"] = height_source
    return {
        "metadata": dict(meta),
        "type": "Prism",
        "uuid": uuid_s,
        "matrix": [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, float(height_m), 0, cx, cy, 0, 1],
        "properties": props,
        "position": {"x": cx, "y": cy, "z": 0},
        "height": float(height_m),
        "segments": {
            "metadata": dict(meta),
            "type": "Segments",
            "uuid": uuid_s + "-seg",
            "matrix": [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, cx, cy, 0, 1],
            "properties": {"showEdge": False},
            "position": {"x": cx, "y": cy, "z": 0},
            "size": 3,
            "coordinates": flat,
            "filled": False,
            "closed": True,
        },
    }


def element_from_linestring(line: LineString, tags: Optional[dict] = None,
                            uuid_s: Optional[str] = None) -> dict:
    """shapely LineString(世界系米)→ Segments 道路元素(RAW 变体)。"""
    flat: list[float] = []
    for x, y in line.coords:
        flat += [float(x), float(y), 0.0]
    n = len(flat) // 3
    cx = sum(flat[i * 3] for i in range(n)) / n
    cy = sum(flat[i * 3 + 1] for i in range(n)) / n
    tags = dict(tags or {})
    uuid_s = uuid_s or str(_uuid.uuid4()).upper()
    return {
        "metadata": {"protocol": "archijson", "version": 0.1, "type": "Geometry"},
        "type": "Segments",
        "uuid": uuid_s,
        "matrix": [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, cx, cy, 0, 1],
        "properties": {"showEdge": True, "tags": tags, "type": "road"},
        "position": {"x": cx, "y": cy, "z": 0},
        "size": 3,
        "coordinates": flat,
        "filled": False,
        "closed": False,
    }


def dump_archijson(elements: list[dict],
                   properties: Optional[dict] = None) -> dict:
    """元素列表 → archijson 顶层 dict(load_site 能读回,ANYPlace 能打开)。"""
    props = {"VERSION": "1.0", "NAME": "anyplace-json generative output"}
    if properties:
        props.update(properties)
    return {"geometryElements": elements, "properties": props}


def save_archijson(path: Union[str, Path], elements: list[dict],
                   properties: Optional[dict] = None) -> Path:
    """dump_archijson 的落盘版。"""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(dump_archijson(elements, properties), ensure_ascii=False),
                 encoding="utf-8")
    return p
