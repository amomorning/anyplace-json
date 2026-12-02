---
name: anyplace-json
description: >
  Read and analyse ArchiJSON exported from ANYPlace (an OSM site-model web
  app) and rebuild it into general-purpose shapely geometry plus a half-edge
  site graph. `any-place-output.archijson` stores scene snapshots
  (Prism / Segments elements) whose coordinates come in RAW (world) or
  CENTERED (centroid-origin) variants, heights follow three tag rules
  (height / levels×3.3 / estimated), and the center lat/lon is NOT stored.
  Rebuilds world-space footprints (buildings / roads / blocks), recovers the
  geographic center by pairing with the Overpass .geojson export (≤0.3 m
  RMS), then restores the site graph: road centerlines → snapped &
  planarized nodes → half-edges → block faces with buildings/blocks
  attached. Built for architecture students and generative design:
  footprint / floors / GFA / per-block coverage / FAR, half-edge traversal,
  and write-back of generated Prism/Segments via dump_archijson. Use when a
  task involves any-place-output.archijson, anyplace, ANY Place, archijson,
  OSM 场地基底, 场地 graph, 半边数据结构, half-edge, 街区, 建筑占地,
  容积率, 覆盖率, 路网, 生成设计, 地理配对.
---

# ArchiJSON(ANYPlace 场地基底)读取、场地 graph 与生成设计

ANYPlace(从 OpenStreetMap 取回真实场地并导出 ArchiJSON 的网页应用)吐出三个文件,本技能**只读**它们,不连平台、不联网:

| 文件 | 内容 | 本技能怎么用 |
|---|---|---|
| `any-place-output.archijson` | 场景对象快照:`{geometryElements: [...], properties}` | 主读入对象 |
| `any-place-output.geojson` | **Overpass JSON**(不是 RFC 7946):同一次 OSM 拉取的原始 way/node | 地理配对的另一端 |
| `any-place-output.obj` | 建筑 + 地块的网格(z 向上,米) | 不解析,要网格用 trimesh 读 |

这个技能的用途:给建筑设计(尤其学生作业与生成设计)当**场地基底**——从任意地点取回真实场地,还原成通用 shapely 几何与场地 graph(半边数据结构),然后占地、层数、覆盖率、沿街面、街区填充都以此为基础展开。文档只依赖**数据协议**(protocol.md),不依赖导出端实现——实现可能变化,协议不变。

## 读入只有两条路

1. **通用几何**:`load_site(path)` 一行,建筑/道路/地块变成世界坐标(米)的 shapely 对象;`build_site_graph(site)` 再进一步,给出半边场地 graph。
2. **要经纬度**:archijson 不携带中心点经纬度(协议头号约束),先`georeference(site, geojson_path)` 与 .geojson 配对恢复中心点,再用`invert_convert_to_xy()` 把任何本地几何放回经纬度。

拿到文件先看 `site.issues`:最常见的两条是 `random_heights`(一部分楼高度是导出时刻预估的,见下)和 `no_georeference`(提醒做配对)。

## 五条硬性约定

以下五条任何一条漏掉都会"看起来对、结果不对":

| # | 约定 | 漏掉的后果 |
|---|---|---|
| 1 | 坐标原点有两个时代变体:**RAW**(早期导出,coordinates 就是世界坐标,position == 质心)与 **CENTERED**(新版导出,coordinates 以质心为原点)。按数据判别(mean ≈ position 还是 ≈ 0),统一公式 `世界 = position + M线性·(coord − mean(coord))` 两种都覆盖,且场景里被移动过的对象也对 | 直接 `position + coord` → RAW 文件整体双重偏移;只 `coord` → CENTERED 文件塌到原点附近 |
| 2 | 位置单位是**米**;+x 东、+y 北、z 向上;原点 = 用户导出时点击的中心点(文件里没有!) | 单位当毫米/度;当北为 −y |
| 3 | 高度三档(读 tags 而不是 color):`tags.height` 有值用标签;`building:levels` 有值取整层数 × **3.3**;**两者皆无 → 按 [10,30) m 预估**。真实导出里预估楼占比常超 90%——这对场地基底是正常工作方式,但 `b.rule` 会如实标明口径 | 把预估楼高当精确值参与精细对比;重新导出同一场地,这批楼高会变 |
| 4 | 顶点坐标带 **±0.5 m 整米量化误差**(导出端把顶点距离取整到米)。面积/长度是近似值,单个建筑 ±1~2% 很正常;地理配对残差 RMS ~0.25 m 是正常水平,不是 bug | 拿小数点后两位当真;把 0.3 m 配对残差当错位 |
| 5 | 地块(block)可能把外环与洞**拼在一条 Segments** 里,且 MultiPolygon 在导出端被静默丢弃;建筑只收 OSM `way`,**relation(带庭院的多轮廓楼)不在文件里** | 带洞地块画成实心;以为拿到了全部建筑 |

另两条纯数据约束:

- **OSM id 不进 archijson**:元素只留 `geometry + tags`,要跟 .geojson关联只能按形状/名称配对(`georeference()` 已实现)。
- 环**首尾重复**(OSM closed way 习惯),读入器已去重;shapely 构面后无此问题。

## 场地 graph:半边数据结构(核心)

`build_site_graph(site)` 从道路中心线还原场地 graph,学生做沿街界面、街区填充、路网可达性,从这层进:

```python
from anyplace_graph import build_site_graph, format_summary

g = build_site_graph(site)          # 可选 snap_tol(默认 1.0 m)
g.nodes[i].x, g.nodes[i].y          # 节点 = 路口/端头(.out 已按方位角 CCW 排序)
h = g.halfedges[k]                  # 半边 = 有向路段
h.origin; h.target; h.twin          # 拓扑:twin 相邻成对(id ^ 1)
h.nxt; h.prv; h.face                # 同面环游链
h.line; h.length_m; h.road_index    # 几何与来源(可回查 highway 类别)
f = g.faces[j]                      # 面 = 街区(有界面);is_outer 为外部面
f.polygon; f.area_m2                # 面多边形(嵌套环路自动成洞)
g.face_stats(j)                     # 挂接建筑数 / 占地 / GFA / 覆盖率 / 容积率
g.face_at(x, y)                     # 坐标 → 街区
g.building_face; g.block_face       # 建筑/地块下标 → 面 id
g.unassigned_buildings              # 落在闭合街区之外的建筑(路网不闭合处)
format_summary(g)                   # 人读摘要
```

构建过程(纯 shapely,教学可讲):端点按容差**吸附**成路口 → 交叉处**平面化**切段 → 半边 + 旋转系统(出边按方位角 CCW 排序)→ 面环游`next(h) = σ_prev(twin(h))` → `polygonize` 构面(悬空路折返自然零面积)→嵌套环路成洞 → 建筑与地块按 representative_point 挂到**最小包含面**。

两点如实说明:半边面的口径是**道路中心线围合**,比地块多出缓冲带;路网不成环处(场地边界、断头路)没有面,那里的建筑在`g.unassigned_buildings` 里,属数据本性而非错误。南京真实导出的回归数字(144 节点 / 177 边 / 19 街区面)锁在测试里。

## 体检(读入后第一件事)

| issue code | 含义 | 处理 |
|---|---|---|
| `random_heights` | n 栋楼无 height/levels 标签,高度按 [10,30) 预估 | 楼层数/密度统计按口径分开;或只统计占地 |
| `no_georeference` | archijson 未带中心点(当前导出必出现) | 要经纬度跑 `georeference()`;若未来导出写入 properties.CENTER,读入器会直取并改报 `center_from_export` |
| `height_edited` | 导出后手动改过高度(tags 推得值 ≠ 元素值) | 元素高度优先,标签是导出前旧值 |
| `hole_concatenated` | 单条 Segments 含外环+洞,已切分 | 已自动处理,interiors 里有洞 |
| `degenerate_ring` | 顶点 <3,构面失败 | 保留记录、几何置空 |
| `unknown_element_type` | 非 Prism/Segments 或非 building/road/block | 进 `site.other_elements`,跳过 |
| `not_anyplace_export` | properties.NAME 不是 ANYPlace(可能是别的应用的导出) | 仍按协议解析,谨慎对待 |

## 验证实现是否正确

1. **黄金值对账**:`convert_to_xy` 复刻导出投影(x = d·sin(方位角),y = d·cos(方位角),距离取整到整米,恒向线方位角;见 algorithms §1)。回归表 `tests/golden_convert_xy.jsonl` 收录 12 组黄金值(同点、跨半球、高纬、日界线),Python 实现逐组相等到 1e-6 米。
2. **真实文件回归**:`assets/reference-nanjing.archijson`(南京玄武区,2024-11-11):113 建筑 / 97 道路 / 50 地块;高度规则 1/8/104;占地合计120104.6 m²;路网 16018.5 m;地块 573306.7 m²;场地 graph 144 节点 /177 边 / 19 街区面 / 挂接建筑 56。
3. **地理配对**:同一次导出的 .geojson,恢复中心 `(32.057978, 118.789040)`,113/113 匹配,RMS 0.259 m;反投影同名建筑质心差 <1 m。
4. **坐标原点变体**:合成样例 `assets/sample-site.archijson` 同时含 RAW +CENTERED 元素、被平移的对象、带洞地块、退化环、未知类型——一套公式全过。
5. **半边不变量**:`g.invariant_check()` 校验 twin 互指、面唯一、环游链完整;合成拓扑(三角形、T 型路口、2×2 路网、死胡同、自环、嵌套环路、吸附容差、交叉切分)各有专项用例。

## 直接可用的实现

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
b.height_m; b.rule            # 高度与口径 'height'|'levels'|'random'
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

命令行**不需要记参数**:直接跑,列出 `./data/*.json` 让你选文件、选动作;每步打印用到的图元与算法(内容就是 `report.PIPELINE`)。

```bash
uv run python scripts/anyplace_inspect.py              # 交互:选文件 → 选动作
uv run python scripts/anyplace_inspect.py plan.archijson   # 脚本用法:只打印摘要
```

菜单:`1` 摘要表、`2` 场地 graph(半边结构摘要)、`3` 地理配对(恢复中心点经纬度)、`4` 讲解。

技能自带两个样例:`assets/sample-site.archijson`(合成,覆盖全部协议变体与边界情况)、`assets/reference-nanjing.archijson + .geojson`(真实导出,回归对账);`tests/` 53 个用例锁住以上全部数字。

## 常见追问怎么回

- "每栋楼多高" → `b.height_m`;先看 `b.rule`:标高/层数是 OSM 真值,预估楼是导出时刻的典型体量,重新导出会变,统计时分开口径即可。
- "建筑面积/容积率" → `b.gfa_m2`(floors × 占地;levels 规则精确,其余估计)。想要街区口径的覆盖率/容积率用 `g.face_stats(face_id)`。
- "路有多宽" → 数据里没有,道路只有中心线;OSM tags 偶有 `width` 字符串,不可靠。画缓冲带按 highway 类别假设宽度是设计决策。
- "场地在哪 / 经纬度" → 文件里没有;`georeference()` 用 .geojson 配对恢复(RMS ~0.25 m),或已知中心点时直接用 `invert_convert_to_xy(center, x, y)`。
- "沿街 / 街区" → `g.faces` 就是街区;`h.twin`/`h.nxt` 可遍历路网两侧。
- "带庭院的大楼呢" → OSM relation 不在当前导出里,archijson 里没有这项数据。
- "3D" → obj 文件就是建筑+地块网格(z 向上,米);archijson 的 Prism 是底面轮廓 + height 拉伸,要 GLB 自己 extrude(recipes §2)。
- "我生成的新体量能放回 ANYPlace 吗" → 能:`element_from_polygon` + `save_archijson` 写回 archijson,ANYPlace 场景直接打开。
- "两份 archijson 是同一次导出吗" → 对比 `properties.DATE` + 匹配数:`georeference` 匹配率低/RMS 大 = 不同场次或场景被大改过;预估楼高度不同是预期差异,不算场景变化。

## 文件

```
SKILL.md                     技能正文(协议要点、五条约定、场地 graph、体检、验证)
README.md                    仓库说明(定位、上手)
references/protocol.md       数据协议(archijson 字段/单位/变体/异常 + geojson + obj)
references/algorithms.md     算法(导出投影与量化、坐标原点两变体、配对反演、半边构建)
references/recipes.md        分析配方(体量/街区/沿街/回写/可达性)
scripts/anyplace_io.py       读入器:协议 → 通用几何 + georeference + 回写(只依赖 shapely)
scripts/anyplace_graph.py    场地 graph:半边数据结构(吸附/平面化/旋转系统/面环游/挂接)
scripts/anyplace_report.py   摘要 + PIPELINE 图元对照表
scripts/anyplace_inspect.py  交互式 CLI(选文件 → 选动作 → 打印用到的图元)
assets/sample-site.archijson 合成样例(RAW+CENTERED、三种高度规则、带洞地块…)
assets/reference-nanjing.*   真实导出(回归对账;数据 © OpenStreetMap 贡献者,ODbL)
tests/                       53 个用例(含黄金值对账 + 真实文件回归 + 半边不变量)
```
