---
name: anyplace-json
description: >
  Read ANYPlace archijson exports (OSM site captures) into shapely geometry
  and a half-edge site graph. Coordinates come in RAW (world) or CENTERED
  (centroid-origin) variants; heights follow three tag rules (height /
  levels×3.3 / estimated); new exports carry center lat/lon in
  properties.CENTER (legacy ones need pairing with the Overpass .geojson
  export) plus properties.osm ids, heightSource and a bbox boundary ring.
  Road centerlines → nodes → half-edges → block faces, with
  buildings/blocks attached per face. For architecture students and
  generative design. Use when a task involves any-place-output.archijson,
  anyplace, ANY Place, archijson, OSM 场地基底, 场地 graph, 半边数据结构,
  街区, 建筑占地, 容积率, 覆盖率, 路网, 生成设计, 地理配对.
---

# ArchiJSON(ANYPlace 场地基底)读取与场地 graph

ANYPlace 导出三个文件,本技能只读:archijson(主读)、geojson(Overpass JSON,配对用)、obj(建筑+地块网格,z 向上)。用途:建筑设计(尤其学生作业与生成设计)的场地基底——通用 shapely 几何 + 场地半边 graph。文档只依赖数据协议(protocol.md),不依赖导出端实现。

## 读入两条路

1. `load_site(path)` → shapely 几何;`build_site_graph(site)` → 半边场地 graph。
2. 要经纬度:新版导出 `site.center` 直取(properties.CENTER);旧版用 `georeference(site, geojson)` 配对恢复,`invert_convert_to_xy()` 把任何本地几何放回经纬度。

先看 `site.issues`:`random_heights`(尚未定高的楼)、`no_georeference`(提醒配对)。

## 协议要点(读对数据的前提)

| # | 要点 | 漏掉的后果 |
|---|---|---|
| 1 | 坐标原点两变体:**RAW**(早期导出,coordinates 即世界坐标)/ **CENTERED**(新版,质心为原点);统一公式 `世界 = position + M线性·(coord − mean)` | RAW 双重偏移;CENTERED 塌到原点 |
| 2 | 单位米;+x 东、+y 北、z 向上;原点 = 导出时点击的中心点(新版在 `properties.CENTER`,旧版不在文件里) | 单位/轴向错 |
| 3 | 高度三档看 tags:`height` 标签 / `building:levels` × 3.3 / 皆无按 [10,30) 预估(新版按 OSM id 播种,可复现)。前端可逐栋改高,导出常已改好——元素值优先;新版 `properties.heightSource` 显式标来源 | 高度口径错 |
| 4 | 顶点带 ±0.5 m 整米量化;单栋面积 ±1~2% 正常;配对 RMS ~0.25 m 正常 | 把量化当错误 |
| 5 | 外环与洞可能拼在一条 Segments(读入器已切);新版收录 relation 建筑与 MultiPolygon 地块(旧版没有),图框环作 `properties.type='bbox'` 元素 | 带洞画实心;旧版导出漏楼 |

另两条:新版导出 `properties.osm = {type,id}` 直连 OSM(旧版不进文件,与 .geojson 只能按形状/名称配对,`georeference()` 已实现);环首尾重复(读入器已去重)。

## 场地 graph:半边数据结构(核心)

```python
from anyplace_graph import build_site_graph, format_summary

g = build_site_graph(site)          # 可选 snap_tol(默认 1.0 m)
g.nodes[i].x, g.nodes[i].y          # 节点 = 路口/端头(.out 按方位角 CCW 排序)
h = g.halfedges[k]                  # 半边 = 有向路段
h.origin; h.target; h.twin          # twin 相邻成对(id ^ 1)
h.nxt; h.prv; h.face                # 同面环游链
h.line; h.length_m; h.road_index    # 几何与来源(highway 类别可回查)
f = g.faces[j]                      # 面 = 街区;is_outer 为外部面
f.polygon; f.area_m2                # 面多边形(嵌套环路自动成洞)
g.face_stats(j)                     # 挂接建筑数 / 占地 / GFA / 覆盖率 / 容积率
g.face_at(x, y)                     # 坐标 → 街区
g.building_face; g.block_face       # 建筑/地块下标 → 面 id
g.unassigned_buildings              # 路网不闭合处无面,建筑落在这里
format_summary(g)                   # 人读摘要
```

构建:端点吸附 → 交叉平面化 → 半边 + 旋转系统(出边按方位角 CCW)→ 面环游 `next(h) = σ_prev(twin(h))` → polygonize 构面 → 嵌套环路成洞 → 建筑地块挂最小包含面。面的口径是道路中心线围合;新版导出带图框环时并入作外部边界(对应半边 `road_index=-1`),边界街区可以闭合;公式见 algorithms.md。

## 体检(读入后第一件事)

| issue code | 含义 | 处理 |
|---|---|---|
| `random_heights` | 尚未在前端定高的楼,高度按 [10,30) 预估(新版可复现) | 高度结论按口径分开;或回前端改高再导出 |
| `center_from_export` | 新版导出带 properties.CENTER | 免配对,`site.center` 直取 |
| `no_georeference` | 文件未带中心点(旧版导出) | 要经纬度跑 `georeference()` |
| `bbox_ring` | 新版导出带图框环 | 已入 `site.bbox_ring`;graph 并入作外部边界 |
| `height_edited` | 高度被人工定义过(旧版无标记时的启发式;新版看 `height_source`) | 以元素高度为准 |
| `hole_concatenated` | 单条 Segments 含外环+洞 | 已自动切分,interiors 里有洞 |
| `degenerate_ring` | 顶点 <3 | 保留记录、几何置空 |
| `unknown_element_type` | 非 Prism/Segments 或非 building/road/block | 进 `site.other_elements` |
| `not_anyplace_export` | properties.NAME 不是 ANYPlace | 仍按协议解析 |
| `gbk_name_mojibake` | 文件被按 GBK 保存(Windows ANSI),中文名乱码 | 已无损修复 name(tags 原样);根治请另存为 UTF-8 |

## 验证

`tests/` 61 个用例:黄金投影值对账、南京真实文件回归(113 建筑 / 97 道路 /50 地块;graph 144 节点 / 177 边 / 19 街区面)、半边不变量与合成拓扑。

## 用法

```bash
uv add shapely                 # 唯一依赖
cp <skill>/scripts/anyplace_io.py .      # 协议 → 通用几何
cp <skill>/scripts/anyplace_graph.py .   # 场地 graph(半边结构)
cp <skill>/scripts/anyplace_report.py .  # 摘要与 PIPELINE 对照表
```

```python
from anyplace_io import load_site, georeference, element_from_polygon, save_archijson
from anyplace_graph import build_site_graph
import anyplace_report as report

site = load_site("any-place-output.archijson")   # 路径 / JSON 字符串 / dict
print(report.format_summary(site))

b = site.buildings[0]
b.polygon                     # 世界系占地(shapely Polygon, 米)
b.height_m; b.rule            # 高度与口径
b.floors; b.gfa_m2            # 层数与建筑面积(levels 精确,其余估计)
site.roads[0].line            # 道路中心线(LineString;数据里没有宽度)
site.blocks[0].polygon        # 地块(可能带洞)
site.bounds                   # 场地外接框(米)

g = build_site_graph(site)    # 场地 graph(见上节)

# 生成设计回写:新体量导回 archijson(ANYPlace 可直接打开)
els = [element_from_polygon(poly, 24.0, {"building": "yes", "height": "24"})
       for poly in my_generated_massing]
save_archijson("generated.archijson", els)
```

交互 CLI:`uv run python scripts/anyplace_inspect.py`,菜单:摘要 / 场地 graph / 地理配对 / 讲解;每步打印用到的图元与算法(`report.PIPELINE`)。

样例:`assets/sample-site.archijson`(合成,覆盖协议变体与边界情况)、`assets/reference-nanjing.*`(真实导出,回归对账)。

## 常见追问

- 多高 → `b.height_m`(元素值,前端改过即改过的值);`b.rule` 标口径。
- 覆盖率 / 容积率 → `g.face_stats(face_id)`;占地/GFA 逐楼看属性。
- 路宽 → 数据里没有,按 highway 类别假设是设计决策。
- 经纬度 → `georeference()` 配对恢复,或已知中心点用 `invert_convert_to_xy()`。
- 新体量放回 → `element_from_polygon` + `save_archijson`。
- relation 建筑 / MultiPolygon 地块 → 旧版导出不收录(整栋楼 / 整块地消失);新版每 outer 一条 Prism、MultiPolygon 逐面拆块。

## 文件

```
SKILL.md                     技能正文(协议要点、场地 graph、体检、用法)
README.md                    仓库说明(定位、上手)
references/protocol.md       数据协议(archijson 字段/单位/变体/异常 + geojson + obj)
references/algorithms.md     算法(导出投影与量化、坐标原点两变体、配对反演、半边构建)
references/recipes.md        分析配方(体量/街区/沿街/回写/可达性)
scripts/anyplace_io.py       读入器:协议 → 通用几何 + georeference + 回写(只依赖 shapely)
scripts/anyplace_graph.py    场地 graph:半边数据结构
scripts/anyplace_report.py   摘要 + PIPELINE 图元对照表
scripts/anyplace_inspect.py  交互式 CLI
assets/sample-site.archijson 合成样例(RAW+CENTERED、三种高度规则、带洞地块…)
assets/reference-nanjing.*   真实导出(回归对账;数据 © OpenStreetMap 贡献者,ODbL)
tests/                       61 个用例
```
