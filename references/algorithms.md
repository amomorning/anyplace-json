# 算法(读入器与配对的公式口径)

本文给出读入器、地理配对与场地 graph 用到的每个公式,按**协议口径**推导(协议事实见 `protocol.md`);不绑定导出端实现——实现可能变化,协议不变。

## 1. 导出投影:经纬度 → 本地米(golden 对账)

协议(protocol §7):

```
d = 球面大圆距离(c → v),R = 6378137(WGS84 长半轴),取整到整米
bearing = 恒向线方位角(c → v),atan2(Δλ, ΔΨ),度,[0, 360)
x = d · sin(bearing);y = d · cos(bearing)
```

- 距离公式:`acos(sinφ1sinφ2 + cosφ1cosφ2cosΔλ) × R` 后取整到米——这是顶点 ±0.5 m 径向误差(协议 §7)的来源。
- 方位角:`ΔΨ = ln(tan(φ2/2+π/4) / tan(φ1/2+π/4))`,Δλ 卷绕到 (−π, π]。

复刻:`anyplace_io.geolib_get_distance / geolib_get_rhumb_line_bearing /convert_to_xy`(函数名里的 geolib 只是历史记号)。对账:`tests/golden_convert_xy.jsonl`收录 12 组黄金值(同点、跨半球、高纬 89°、日界线 ±180°),Python 实现逐组相等到 1e-6 米。

推论(协议级):

- 所有顶点落在**整数半径圆**上(x²+y² 是完全平方数般的整数)。
- 顶点间相对误差:同一建筑的顶点各自独立取整,边长误差 ≤ ~0.7 m(对角累加)。
- 换投影中心只近似平移:恒向线方位角随原点收敛(经度线汇聚),站点尺度≤2 km 时差异 ≪1 m,小于量化噪声——这是地理配对只解平移的理论依据。

## 2. 坐标原点两变体与统一还原

数据里坐标原点有两个时代变体(protocol §4),按数据判别:

| 变体 | mean(coordinates) | 世界坐标 |
|---|---|---|
| RAW(早期导出) | ≈ position(≠0) | = coordinates 本身 |
| CENTERED(新版导出) | ≈ 0 | = position + coordinates |

统一公式(用户移动/旋转/缩放过的对象也对——那些只改 matrix/position):

```
世界 = position.xy + M线性 · (coord − mean(coordinates))
```

- M线性 = matrix 列主序的 2×2 部分(e0,e1,e4,e5);平移分量不用矩阵(以 position 字段为准),否则 RAW 变体会双重平移。
- 验证:合成样例里"平移过的楼"(CENTERED + moved_by (10,5))还原质心与定义值差 <1.5 m(整米量化主导);两份真实文件 113 栋全部有效构面。
- 教训(踩过):直接 `position + coord` 会让 RAW 文件整体偏移一个质心——质心 ≈ 场地中心,视觉上"整个场地被放大 2 倍",极易误判为缩放系数。判别特征:逐栋面积比不均匀(0.95–3.3)而整体相似拟合却给出 scale≈2。

## 3. 环切分(拼接坐标串还原)

地块的坐标串可能是"外环+所有内环首尾相接"的单一坐标串(每环自闭合,协议 §5)。还原算法(读入器 `split_concat_rings`):

```
s = 0
while s < n−2:
    i = 最小的 i ≥ s+2 使 pts[i] == pts[s]
    若无 → 开环,输出 pts[s:] 结束
    输出环 pts[s..i];s = i+1
```

- 常规单环(首尾重复)返回单环,零副作用。
- 切出的环:第一个为外环,其余与外环做 contains(representative_point) 判洞。
- 构面后 shapely 自动闭合并去重首点;无效面 buffer(0) 兜底,再失败按退化处理。

## 4. 高度规则判定(读 tags,别信 color)

```
rule = 'height'  if tags.height 有值
     = 'levels'  elif tags['building:levels'] 有值(取整层数 × 3.3)
     = 'random'  else([10,30) 预估)
```

- 元素高度 = 元素顶层 `height` 字段(= matrix[10]),手动改高只体现在这里。
- `|元素高 − 标签推得高| > 1 m` → `height_edited`(info):用户改过。
- `floors`:levels 规则 = 标签层数(精确);其余 = `max(1, round(h/3.3))` 估计。
- `gfa_m2 = floors × footprint_area`(levels 精确、其余估计,报告里分开)。

## 5. 地理配对(georeference)

问题:archijson 无地理参考;.geojson(Overpass JSON)有原始经纬度;两边没有共同 id(protocol §8)。解法利用 §1 的推论——换中心 ≈ 平移:

```
输入:site(buildings[i].polygon 世界系)、overpass(ways[].geometry 经纬度)
1. c0 = OSM 建筑顶点经纬度均值(临时投影中心)
2. OSM 建筑 → convert_to_xy(c0, ·) → shapely Polygon → 质心
3. 初始平移 shift = mean(site质心) − mean(osm质心)
4. 迭代(阈值 25 → 5 → 2 m):
     贪心配对(同名建筑 −name_weight·threshold 强优先;最近邻;一对一)
     shift = mean(site质心 − osm质心)(配对上的)
5. 残差 RMS = sqrt(mean(|site − (osm+shift)|²))
6. 中心 = invert_convert_to_xy(c0, −shift.x, −shift.y)
```

实测(南京玄武区参考对):113/113 匹配,RMS **0.259 m**,中心(32.05797813631, 118.78903980256584);用恢复中心反投影 OSM 同名建筑,质心差中位 0.25 m、<1 m(同名歧义如"中大院"多栋除外)。

残差大意味着什么:配对错(不同场次导出)、场景被大改、或建筑被手动移动——动作 3 的输出把这类建筑暴露出来。

## 6. invert_convert_to_xy(反演中心点)

朴素有限差分牛顿会**退化**:距离被取整成阶梯函数,差分步长(1e-6 rad ≈0.06 m)几乎总是落在同一阶内,雅可比丢失距离分量,只在"运气好"时收敛。正确做法是对两个方程用解析导数:

```
F1(φ,λ) = acos(sinφ1sinφ + cosφ1cosφcosΔλ)·R − round(hypot(x,y))     [米]
F2(φ,λ) = atan2(Δλ, ΔΨ) − atan2(x, y)                                 [弧度,卷绕]

∂F1/∂φ = −R(sinφ1cosφ − cosφ1sinφcosΔλ)/√(1−f²)
∂F1/∂λ =  R·cosφ1cosφ·sinΔλ/√(1−f²)
∂F2/∂φ = −Δλ/(Δλ²+ΔΨ²) / cosφ        (因 ∂ΔΨ/∂φ = 1/cosφ)
∂F2/∂λ =  ΔΨ/(Δλ²+ΔΨ²)
```

- 半径目标必须取 `round(hypot(x,y))`(导出坐标本来就在整数圆上;任意输入吸到最近圆,≤0.5 m 径向差)。
- 收敛判据 F1<1e-13 rad 且 F2<1e-13,实测 2–3 步。
- 精度实测:图像点重投影误差 <1e-5 m;前向→反演→与原始经纬度比,≤0.55 m(量化极限,不是求解器误差)。

## 7. 布局量(面积 / 长度 / 覆盖率)的口径

- 占地面积:`Polygon.area`(世界系,米²)。整米量化下单栋 ±1~2% 噪声,求和后按 √n 收敛——合计值比单栋值可信。
- 路网长度:`LineString.length` 中心线;类别分布按 `tags.highway`。
- 建筑覆盖率 = Σ占地 / Σ地块面积;仅当两份几何都非空才有意义。
- GFA 估计只在 levels 规则楼上是"精确口径"(OSM 层数 × 占地),报告/配方必须把它与估计值分开。

## 8. 场地 graph(半边结构)构建

目标:道路中心线 → 可遍历的平面图(节点=路口,半边=有向路段,面=街区),建筑/地块挂接到面。实现在 `anyplace_graph.py`,纯 shapely。

**吸附与平面化**

1. 全部路段端点按 `snap_tol`(默认 1 m;顶点本身带 ±0.5 m 量化,OSM 拓扑缺口常见 0.5~2 m)网格聚类并查并;簇锚点取均值。
2. 他线端点锚投影到本线上(`distance ≤ tol` 才算,T 型路口);交叉处取两线 intersection 点再切(平面化,桥隧未分层时按平面路口处理)。
3. 切段用 `substring(t0, t1)`,段端点坐标**替换为锚点精确值**——节点合并靠坐标一致,不能靠再吸附一遍。

**旋转系统与面环游**

- 每条切段拆成一对半边(twin 相邻成对,id ^ 1);每节点出边按方位角 `atan2` 升序(CCW)排序,记 σ(v)。
- 面环游规则:`next(h) = σ_prev(twin(h))`(twin 后按 CCW 序退一位)。可推导:有界面逆时针(鞋带面积为正),外部面顺时针(为负);死胡同让环游折返(两侧同面),无路口环路是一个自环边——同一套规则天然覆盖。
- 面多边形不用手工构环:对面的半边集合做 `unary_union + polygonize`,环路自动成面,折返段零面积自然丢弃;嵌套分量的外部环完整落在某有界面内时,作为洞 difference 进去(取最小包含面)。

**挂接**

- 建筑/地块取 `representative_point()`,STRtree `within` 查询(shapely 2 的谓词方向是 `input.pred(tree)`,点找面用 within 不是 contains),多个命中取**最小包含面**(嵌套时内层优先)。
- 路网不成环处(边界、断头路)没有面,那些建筑/地块进 unassigned列表——这是中心线数据的本性,不是错误。

**复杂度与稳健性**

- 交叉检测 O(n²) 带外接框预筛;百条道路的场地毫秒级。
- `g.invariant_check()` 校验:twin 互指、面唯一、prv/nxt 链完整;构建结束时自动跑一遍,坏了会写进 `g.issues`。

## 9. 通用几何回写(shapely → archijson)

生成设计要能把新体量放回 ANYPlace 场景。回写器(`element_from_polygon / element_from_linestring / save_archijson`)按 **RAW 变体**构造,与读入端同一套公式自洽:

- 环首尾重复;coordinates 平铺世界坐标 [x,y,0,...];
- position = 坐标均值(RAW 语义:position 恰为质心记录);
- matrix 列主序 e10 = 高度(Prism),道路 closed=false;
- color 按 tags 规则给(有 height→白色,有 levels→蓝,否则→棕),ANYPlace 里的渲染与读回都一致。

读回验证:`load_site(save_archijson(...))` 面积/质心逐位复原(测试 `test_roundtrip_polygon_to_archijson`)。
