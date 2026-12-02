# 分析与生成配方(在 anyplace_io / anyplace_graph 之上,每条 10–30 行)

坐标系:世界系,米,+x 东 +y 北 z 上;要经纬度先 georeference(SKILL.md 路线 2)。

## 1. 场地基底速览(名称 / 高度口径 / 占地 / 层数 / GFA)

```python
from anyplace_io import load_site
site = load_site("any-place-output.archijson")
rows = []
for b in site.buildings:
    if b.polygon.is_empty:
        continue
    rows.append({
        "name": b.name, "building": b.tags.get("building"),
        "rule": b.rule, "height_m": b.height_m,
        "footprint_m2": round(b.footprint_area_m2, 1),
        "floors": b.floors, "gfa_m2": round(b.gfa_m2, 1),
    })
rows.sort(key=lambda r: -r["footprint_m2"])
```

注意:统计"平均层数/容积率"时先看 `site.issues` 里 `random_heights` 的规模;预估楼的 floors 是估计值,建议单独成列或按口径分开,精确值(标高/层数)另算。

## 2. 拉伸 3D(GLB)

archijson 的建筑就是"底面轮廓 + height",拉伸即得体量:

```python
import trimesh
from trimesh.creation import extrude_polygon

meshes = []
for b in site.buildings:
    if b.polygon.is_empty:
        continue
    m = extrude_polygon(b.polygon, b.height_m)
    m.visual.face_colors = [200, 200, 200, 255]
    meshes.append(m)
trimesh.util.concatenate(meshes).export("site.glb")
```

预估楼 = 尚未在前端定高的楼;体量对比前建议回 ANYPlace 改高重新导出,或按推敲值替换。地块贴地层(z −1~0),要地面效果可单独拉 0.2 m。

## 3. 街区填充(在面上布置新体量,再回写 archijson)

场地 graph 的每个面就是一块可设计的地。示例:在每个街区里放一个占街区面积 1/4 的方楼,导回 archijson:

```python
from anyplace_io import element_from_polygon, save_archijson
from anyplace_graph import build_site_graph
from shapely.affinity import scale
from shapely.geometry import box

g = build_site_graph(site)
els = []
for f in g.faces:
    if f.is_outer or f.polygon.is_empty or f.area_m2 < 400:
        continue
    lot = f.polygon.minimum_rotated_rectangle
    lot = scale(lot, xfact=0.5, yfact=0.5)          # 占街区 1/4 的用地
    tower = box(*lot.bounds)                        # 再取内接矩形当楼
    els.append(element_from_polygon(tower, 24.0,
                                    {"building": "yes", "height": "24"}))
save_archijson("infill.archijson", els)
```

生成的 archijson 在 ANYPlace 里直接打开,和原场地同坐标系。

## 4. 沿街界面(道路缓冲带 + 挂接判断)

```python
from shapely.ops import unary_union

roads = unary_union([r.line for r in site.roads
                     if r.highway not in ("footway", "path", "steps")])
street_band = roads.buffer(15.0)                    # 15 m 沿街带,按设计改
for b in site.buildings:
    if b.polygon.is_empty:
        continue
    b.tags["on_street"] = street_band.intersects(b.polygon)
# 想找"沿街空地":街区面减去建筑与内院后落在 street_band 里的部分
for f in g.faces:
    if f.is_outer or f.polygon is None:
        continue
    vacant = f.polygon.difference(unary_union(
        [site.buildings[i].polygon for i in f.buildings])).intersection(street_band)
```

道路没有宽度;缓冲带宽是设计决策(或按 highway 类别分级假设)。

## 5. 半边遍历(路网可达性 / 邻接)

半边结构本身就是入口,不需要图库:

```python
g = build_site_graph(site)
start = g.nodes[0]

# 从 start 沿面环游走一圈(教学:next 指向同一面的下一条半边)
h0 = start.out[0]
walk, h = [], g.halfedges[h0]
while True:
    walk.append(h)
    h = g.halfedges[h.nxt]
    if h.id == h0:
        break

# 路口邻接:节点出的所有半边,对面即邻接路口
neighbors = [g.halfedges[h].target for h in start.out]

# 路网 BFS(按真实折线长度)
from collections import deque
dist = {start.id: 0.0}
q = deque([start.id])
while q:
    u = q.popleft()
    for hid in g.nodes[u].out:
        v = g.halfedges[hid].target
        if v not in dist:
            dist[v] = dist[u] + g.halfedges[hid].length_m
            q.append(v)
```

## 6. 街区口径统计表(覆盖率 / 容积率逐面)

```python
from anyplace_graph import build_site_graph

g = build_site_graph(site)
rows = []
for f in g.faces:
    if f.is_outer:
        continue
    st = g.face_stats(f.id)
    rows.append({"face": f.id, "area_m2": round(st["area_m2"]),
                 "buildings": st["n_buildings"],
                 "coverage": round(st["coverage"], 3) if st["coverage"] else None,
                 "far_est": round(st["far"], 2) if st["far"] else None})
```

口径说明:面面积是**道路中心线**围合,比地块(内缩 2.5 m)略大;路网不成环处没有面,对应建筑在 `g.unassigned_buildings`。逐面数据进 QGIS/表格时,两个口径(地块面积 / 面面积)分开列。

## 7. 与 .geojson 互相标注(两边都要 id 时)

旧版导出没有 OSM id,.geojson 有;配对后可把 id/名称互相回填(新版导出元素带 `properties.osm`,`b.osm_id` 直取,免配对):

```python
from anyplace_io import load_site, load_overpass, georeference
site = load_site("a.archijson")
op = load_overpass("a.geojson")
g = georeference(site, "a.geojson")
lat, lon = g["center"]

# 把每个 OSM way 投影到世界系,按质心就近认领 archijson 建筑
from anyplace_io import convert_to_xy, _ring_polygon
pairs = {}                                     # way_id -> Building
for w in op["ways"]:
    if not (w.get("tags") or {}).get("building"):
        continue
    vs = [convert_to_xy((lat, lon), p["lat"], p["lon"]) for p in w["geometry"]]
    poly = _ring_polygon(vs)
    if poly is None:
        continue
    cand = min(site.buildings, key=lambda b: b.polygon.centroid.distance(poly.centroid))
    if cand.polygon.centroid.distance(poly.centroid) < 2.0:
        pairs[w["id"]] = cand
```

旧版导出要彻底省掉配对,只能等导出端把 OSM id 写进元素属性(新版已支持,`properties.osm`);旧版文件仍按形状/名称配对。

## 8. 两份 archijson 对比(场次 / 版本差异)

```python
s1 = load_site("a.archijson"); s2 = load_site("b.archijson")
assert s1.properties["DATE"] != s2.properties["DATE"]
# 面元对比:按质心就近配对,找消失/新增/变形的建筑
from shapely.geometry import Point
c1 = [b.polygon.centroid for b in s1.buildings if not b.polygon.is_empty]
c2 = [b.polygon.centroid for b in s2.buildings if not b.polygon.is_empty]
# 同一场地两次导出:预估楼高度不同是预期差异,不算场景变化!
```

## 9. 用 .obj 做"真体量"交叉验证

archijson 的 Prism 与 obj 的网格同源(同一场景)。需要精确三角网格时:

```python
import trimesh
m = trimesh.load("any-place-output.obj")   # z 向上、米,与 archijson 同坐标系
print(m.bounds)                             # 应与 site.bounds 对得上
```

## 10. 不确定时的自检清单

- `site.issue_codes()` 有没有 `random_heights`(量大 → 高度结论按口径降级)?
- `not_anyplace_export`?(可能是别的应用的导出,type 语义不同)
- 建筑 / 道路 / 地块计数与 properties.DATE 是否自洽(同一场次)?
- 要经纬度了吗?(archijson 永远不含,必须 georeference 或已知中心)
- 场地 graph 的 `g.unassigned_buildings` 多吗?(路网开敞边界的建筑,统计街区口径时记得它们)
