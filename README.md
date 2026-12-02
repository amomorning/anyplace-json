# anyplace-json

给建筑设计用的**场地基底工具**:用 ANYPlace 从 OpenStreetMap 取回任意地点的真实场地,本仓库把导出的 `any-place-output.archijson` 还原成通用 shapely 几何与场地的**半边数据结构(half-edge)**,供生成设计直接使用。

## 30 秒上手

```python
from anyplace_io import load_site
from anyplace_graph import build_site_graph

site = load_site("any-place-output.archijson")   # 世界坐标(米)的 shapely 几何
for b in site.buildings:
    b.polygon; b.height_m; b.floors              # 占地轮廓 / 高度 / 层数

g = build_site_graph(site)                       # 场地 graph(半边结构)
for f in g.faces:                                # 面 = 街区
    g.face_stats(f.id)                           # 面积 / 挂接建筑 / 覆盖率 / 容积率
for h in g.halfedges:                            # 半边 = 有向路段
    h.origin; h.target; h.twin; h.nxt; h.face
```

不动代码:`uv run python scripts/anyplace_inspect.py`,选文件、选动作(摘要 / 场地 graph / 地理配对 / 讲解)。

## 高度

ANYPlace 前端可逐栋定义建筑高度,导出的数据通常已改好;读入器一律以元素高度为准,`b.rule` 标注口径(`height` / `levels` / `random`,`random` 即尚未定高的楼,新版预估按 OSM id 播种、可复现)。新版导出还带 `properties.heightSource`(`b.height_source`,显式标来源);旧版导出无标记,靠启发式报 `height_edited`。

## 数据

| 文件 | 用途 |
|---|---|
| `any-place-output.archijson` | 主读对象 |
| `any-place-output.geojson` | Overpass JSON,地理配对用 |
| `any-place-output.obj` | 建筑+地块网格(z 向上),要网格用 trimesh 读 |

需要经纬度时:新版导出 `site.center` 直取(properties.CENTER);旧版用 `georeference(site, "any-place-output.geojson")` 配对恢复中心点,`invert_convert_to_xy()` 把任何本地几何放回经纬度。

新版导出还带:`properties.osm = {type, id}`(建筑/道路直连 OSM 与 .geojson,`b.osm_id` / `r.osm_id`)、图框环(`site.bbox_ring`,场地 graph 并入作外部边界,边界街区可闭合)、relation 多轮廓建筑(带庭院的楼,洞在 `polygon.interiors`)、MultiPolygon 地块(逐面拆成多块)。

## 仓库

- `scripts/` —— anyplace_io(读入 + 配对 + 回写)/ anyplace_graph(半边结构)/ report + inspect(摘要与交互 CLI)
- `references/` —— protocol(数据协议)/ algorithms(公式)/ recipes(生成设计配方)
- `tests/` —— 59 个用例

依赖仅 shapely;数据 © OpenStreetMap 贡献者,ODbL 1.0。
