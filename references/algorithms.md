# 算法(读入器与配对的公式口径)

本文按**协议口径**(protocol.md)给出读入器、地理配对与场地 graph 用到的公式;不绑定导出端实现——实现可能变化,协议不变。

## 1. 导出投影:经纬度 → 本地米

```
d = 球面大圆距离(c → v),R = 6378137(WGS84 长半轴),取整到整米
bearing = 恒向线方位角(c → v),atan2(Δλ, ΔΨ),度,[0, 360)
x = d · sin(bearing);y = d · cos(bearing)
```

- 距离公式:`acos(sinφ1sinφ2 + cosφ1cosφ2cosΔλ) × R` 后取整到米——顶点 ±0.5 m 径向误差(protocol §7)的来源。
- 方位角:`ΔΨ = ln(tan(φ2/2+π/4) / tan(φ1/2+π/4))`,Δλ 卷绕到 (−π, π]。

复刻:`anyplace_io.geolib_get_distance / geolib_get_rhumb_line_bearing /convert_to_xy`。对账:`tests/golden_convert_xy.jsonl`,12 组黄金值(同点、跨半球、高纬、日界线),Python 实现逐组相等到 1e-6 米。

推论(协议级):

- 所有顶点落在**整数半径圆**上。
- 同一建筑的顶点各自独立取整,边长误差 ≤ ~0.7 m。
- 换投影中心只近似平移:站点尺度 ≤2 km 时差异 ≪1 m,小于量化噪声——地理配对只解平移的理论依据。

## 2. 坐标原点两变体与统一还原

| 变体 | mean(coordinates) | 世界坐标 |
|---|---|---|
| RAW(早期导出) | ≈ position(≠0) | = coordinates 本身 |
| CENTERED(新版导出) | ≈ 0 | = position + coordinates |

统一公式(用户移动/旋转/缩放过的对象也对——那些只改 matrix/position):

```
世界 = position.xy + M线性 · (coord − mean(coordinates))
```

- M线性 = matrix 列主序的 2×2 部分(e0,e1,e4,e5);平移分量不用矩阵(以 position 字段为准),否则 RAW 变体会双重平移。
- 直接 `position + coord` 会让 RAW 文件整体偏移一个质心,视觉上"整个场地被放大 2 倍"——两变体必须用统一公式。

## 3. 环切分(拼接坐标串还原)

地块的坐标串可能是"外环+所有内环首尾相接"的单一坐标串(每环自闭合,protocol §5)。还原算法(读入器 `split_concat_rings`):

```
s = 0
while s < n−2:
    i = 最小的 i ≥ s+2 使 pts[i] == pts[s]
    若无 → 开环,输出 pts[s:] 结束
    输出环 pts[s..i];s = i+1
```

切出的环:第一个为外环,其余与外环做 contains(representative_point) 判洞;无效面 buffer(0) 兜底。

## 4. 高度规则判定(读 tags,别信 color)

```
rule = 'height'  if tags.height 有值
     = 'levels'  elif tags['building:levels'] 有值(取整层数 × 3.3)
     = 'random'  else([10,30) 预估)
```

- 元素高度 = 元素顶层 `height` 字段(= matrix[10]),以元素值为准。高度来源:新版导出 `properties.heightSource`('user'/'osm'/'estimated')显式直取;旧版无标记,`|元素高 − 标签推得高|> 1 m` → 启发式报 `height_edited`(前端定义过)。
- `floors`:levels 规则 = 标签层数(精确);其余 = `max(1, round(h/3.3))` 估计。
- `gfa_m2 = floors × footprint_area`。

## 5. 地理配对(georeference)

新版导出带 properties.CENTER 时无需配对(`site.center` 直取,`georeference` 返回 `source='export'`)。旧版导出:archijson 无地理参考,.geojson(Overpass JSON)有原始经纬度;两边没有共同 id。换投影中心 ≈ 平移(protocol §7),于是:

```
1. c0 = OSM 建筑顶点经纬度均值(临时投影中心)
2. OSM 建筑 → convert_to_xy(c0, ·) → Polygon → 质心
3. 初始平移 shift = mean(site质心) − mean(osm质心)
4. 迭代(阈值 25 → 5 → 2 m):贪心最近邻配对(同名优先,一对一),
   shift = mean(site质心 − osm质心)
5. 残差 RMS;中心 = invert_convert_to_xy(c0, −shift.x, −shift.y)
```

南京玄武区参考对:113/113 匹配,RMS 0.259 m。

## 6. invert_convert_to_xy(反演中心点)

距离被取整成阶梯函数,有限差分牛顿会退化;对两个方程用解析导数:

```
F1(φ,λ) = acos(sinφ1sinφ + cosφ1cosφcosΔλ)·R − round(hypot(x,y))     [米]
F2(φ,λ) = atan2(Δλ, ΔΨ) − atan2(x, y)                                 [弧度,卷绕]

∂F1/∂φ = −R(sinφ1cosφ − cosφ1sinφcosΔλ)/√(1−f²)
∂F1/∂λ =  R·cosφ1cosφ·sinΔλ/√(1−f²)
∂F2/∂φ = −Δλ/(Δλ²+ΔΨ²) / cosφ        (因 ∂ΔΨ/∂φ = 1/cosφ)
∂F2/∂λ =  ΔΨ/(Δλ²+ΔΨ²)
```

- 半径目标取 `round(hypot(x,y))`(导出坐标在整数圆上;任意输入吸到最近圆)。
- 图像点反演精确到 1e-5 m;反演点与原始经纬度差 ≤0.55 m(量化极限)。

## 7. 布局量(面积 / 长度 / 覆盖率)的口径

- 占地:`Polygon.area`(米²);整米量化下单栋 ±1~2%,求和按 √n 收敛。
- 路网长度:`LineString.length` 中心线;类别按 `tags.highway`。
- 建筑覆盖率 = Σ占地 / Σ地块面积;GFA 只在 levels 规则楼上是精确口径。

## 8. 场地 graph(半边结构)构建

目标:道路中心线 → 平面图(节点=路口,半边=有向路段,面=街区),建筑/地块挂接到面。实现在 `anyplace_graph.py`,纯 shapely。

**吸附与平面化**

1. 端点按 `snap_tol`(默认 1 m)网格聚类并查并,簇锚点取均值。
2. 他线端点锚投影到本线上(T 型路口);交叉处取 intersection 点再切(平面化,桥隧未分层时按平面路口处理)。
3. `substring(t0, t1)` 切段,段端点坐标**替换为锚点精确值**——节点合并靠坐标一致。

**旋转系统与面环游**

- 每条切段拆成一对半边(twin 相邻成对,id ^ 1);每节点出边按方位角升序(CCW)排序,记 σ(v)。
- 面环游:`next(h) = σ_prev(twin(h))`。有界面逆时针(面积为正),外部面顺时针(为负);死胡同折返(两侧同面),无路口环路是自环边——同一套规则覆盖。
- 面多边形:对面的半边集合做 `unary_union + polygonize`,折返段零面积自然丢弃;嵌套分量的外部环作为洞 difference 进最小包含面。

**挂接**

- 建筑/地块取 `representative_point()`,STRtree `within` 查询(shapely 2 的谓词方向是 `input.pred(tree)`),多个命中取最小包含面。
- 路网不成环处没有面,对应建筑/地块进 unassigned 列表——数据本性,非错误。
- `g.invariant_check()` 校验 twin 互指、面唯一、环游链完整。

## 9. 通用几何回写(shapely → archijson)

生成的新体量放回 ANYPlace 场景:`element_from_polygon /element_from_linestring / save_archijson` 按 **RAW 变体**构造,与读入端同一套公式自洽:

- 环首尾重复;coordinates 平铺世界坐标 [x,y,0,...];
- position = 坐标均值;matrix 列主序 e10 = 高度(Prism);道路 closed=false;
- color 按 tags 规则给(height→白,levels→蓝,皆无→棕)。

读回验证:`load_site(save_archijson(...))` 面积/质心逐位复原。
