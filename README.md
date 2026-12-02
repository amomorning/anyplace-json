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

ANYPlace 前端可逐栋定义建筑高度,导出的数据通常已改好;读入器一律以元素高度为准,`b.rule` 标注口径(`height` / `levels` / `random`,`random` 即尚未定高的楼)。

## 数据

| 文件 | 用途 |
|---|---|
| `any-place-output.archijson` | 主读对象 |
| `any-place-output.geojson` | Overpass JSON,地理配对用 |
| `any-place-output.obj` | 建筑+地块网格(z 向上),要网格用 trimesh 读 |

需要经纬度时:`georeference(site, "any-place-output.geojson")` 恢复中心点,`invert_convert_to_xy()` 把任何本地几何放回经纬度。

## 仓库

- `scripts/` —— anyplace_io(读入 + 配对 + 回写)/ anyplace_graph(半边结构)/ report + inspect(摘要与交互 CLI)
- `references/` —— protocol(数据协议)/ algorithms(公式)/ recipes(生成设计配方)
- `tests/` —— 53 个用例

依赖仅 shapely;数据 © OpenStreetMap 贡献者,ODbL 1.0。
