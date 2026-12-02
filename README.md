# anyplace-json

这是给建筑设计用的**场地基底工具**:想在任何一个地点做设计,先用 ANYPlace 从 OpenStreetMap 取回那块场地的真实建筑、道路和地块,导出 `any-place-output.archijson`;本仓库把这个文件还原成**通用的 shapely 几何**,再进一步还原成场地的**半边数据结构(half-edge)**——节点是路口,半边是有向路段,面是街区,建筑与地块挂接在面上。拿到这些,容积率、覆盖率、沿街界面、街区填充这类生成设计就都有了可操作的地基。

## 30 秒上手

```python
from anyplace_io import load_site
from anyplace_graph import build_site_graph

site = load_site("any-place-output.archijson")   # → 世界坐标(米)的 shapely 几何
for b in site.buildings:
    b.polygon; b.height_m; b.floors; b.gfa_m2    # 占地轮廓、高度、层数、面积

g = build_site_graph(site)                       # 场地 graph(半边结构)
for f in g.faces:                                # 面 = 街区
    f.polygon; f.area_m2                         #   面多边形、面积、洞
    g.face_stats(f.id)                           #   挂接建筑数 / 占地 / 覆盖率
for h in g.halfedges:                            # 半边 = 有向路段
    h.origin; h.target; h.twin                   #   拓扑齐全,可自由遍历
    h.nxt; h.prv; h.face
```

不动代码也可以:`uv run python scripts/anyplace_inspect.py`,选文件、选动作(摘要 / 场地 graph / 地理配对 / 讲解),每一步都会打印用到的图元与算法。

## 场地 graph:半边数据结构

这是本仓库的核心。道路中心线经过三步变成可遍历的场地 graph:

1. **吸附与平面化**:OSM 里"视觉相接、坐标不重合"的路口按容差(默认 1 m,顶点本身带 ±0.5 m 整米量化)吸附;A 路中间穿过 B 路的交叉处切开,得到干净的路网节点;
2. **半边**:每条路段拆成一对方向相反的半边(`twin` 互指),每个节点的出边按方位角逆时针排序(旋转系统);
3. **面环游**:按 `next(h) = σ_prev(twin(h))` 走半边,圈出来的有界面就是街区;悬空路(死胡同)让环游折返,独立环路是一个自环边,嵌套环路自动成为外圈的洞。

建筑与地块按位置落进最小的包含面,于是"每个街区有多少楼、覆盖率多少"就是一次求和(`g.face_stats`)。南京玄武区真实导出的回归数字锁在测试里:144 节点 / 177 边 / 19 个闭合街区面(路网中心线只围出实际成环的街区,地块 50 块是导出端另加了图框边界才闭合的,两面口径不同,各按各的用)。

想从半边遍历做设计(沿街找地、邻接分析、路网可达性),数据结构本身就是入口,不需要再引入别的图库。

## 高度是怎么定的

导出端给每栋楼定高度按三档:OSM 有 `height` 标签用标签;有 `building:levels` 标签按层数 × 3.3 m;都没有就按 [10, 30) m 预估一个典型体量。做场地基底这完全够用——预估楼本来就该在设计过程中被推敲和替换;ANYPlace 场景里也可以手动改高再导出。读入器把每栋楼的规则(`b.rule`)如实标出来,统计时可以按口径分开:哪些是精确值、哪些是预估占位,心里有数即可。

## 数据从哪来

在 ANYPlace 网页上:输入中心点 + 半径 → Overpass 拉数据 → 3D 场景(可改高度 / 过滤道路 / 生成地块)→ 导出三件套:

1. `any-place-output.archijson` —— 本工具主读对象
2. `any-place-output.geojson` —— Overpass 原始响应(可用于地理配对)
3. `any-place-output.obj` —— 建筑 + 地块网格

archijson 不携带中心点经纬度;需要真实世界定位时,`georeference()` 与同一次导出的 .geojson 配对即可恢复(RMS ~0.26 m,南京实测);恢复出的中心点配合 `invert_convert_to_xy()` 能把任何本地几何放回经纬度。

## 与 `archijson` pip 包的关系

`pip install archijson`(PyPI 的 ArchiJSON 解析包)把 ArchiJSON 解析成 `Prism / Segments / Mesh` 等对象,做生成设计可以直接用。本仓库不依赖它(只依赖 shapely),读入器额外处理了数据里的几处特殊写法:两种坐标原点变体、外环与内环拼接的坐标串、高度三档、OSM 标签透传。注意 0.1.3 版目前 import 即报错(打包问题),本仓库的读入器不依赖它、不受影响。

## 仓库结构 / 测试

```bash
uv sync                  # 唯一依赖 shapely
uv run pytest -q         # 53 个用例
```

- `scripts/anyplace_io.py` —— 协议 → 通用几何(只依赖 shapely);含地理配对与"几何 → archijson"回写(生成的新体量可以导回 ANYPlace)
- `scripts/anyplace_graph.py` —— 场地 graph:半边数据结构
- `scripts/anyplace_report.py` / `anyplace_inspect.py` —— 摘要表与交互 CLI
- `references/` —— 数据协议、算法复刻、分析配方
- `assets/reference-nanjing.*` —— 真实导出(南京玄武区,2024-11),回归数字锁死;`assets/sample-site.archijson` —— 合成样例,覆盖全部协议变体与边界情况

## 许可与致谢

- 参考导出文件包含 OpenStreetMap 数据:© OpenStreetMap 贡献者,ODbL 1.0。
- 读入器只依赖 shapely。
