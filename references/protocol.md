# ArchiJSON 数据协议(ANYPlace 导出)

本文只依据导出文件本身与真实导出 `assets/reference-nanjing.archijson` 归纳,记录数据**是什么**;读入器如何还原见 `algorithms.md`。导出端的实现不在本文范围(可能变化,协议不变)。

## 1. 顶层结构

```json
{
  "geometryElements": [ ... ],          // 数组
  "properties": {
    "VERSION": "1.0",
    "NAME": "ANY Place (source: OpenStreetMap) ArchiJSON Output",
    "DATE": "11/11/2024, 3:54:46 PM"    // 本地格式,随机器时区/格式
  }
}
```

`geometryElements` 元素可能是 JSON 字符串,读入器要容错。

**文件编码必须是 UTF-8**(JSON 规范,RFC 8259)。Windows 下用 ANSI(GBK)另存会让中文名乱码(GBK 字节常恰好也是合法 UTF-8,静默错读):读入器检测到后按 GBK 无损修复 `name`,记 `gbk_name_mojibake`;tags 原样保留。根治:写入/另存一律 UTF-8。

`properties.CENTER`:新版导出直接携带中心点经纬度 `{"lat": .., "lon": ..}`(读入器也接受 `{"latitude": .., "longitude": ..}` / `[lat, lon]`),直取为 `site.center`,免地理配对;旧版导出没有这个字段,读入器对新旧两种导出两态兼容。

## 2. 元素公共字段

| 字段 | 类型 | 语义 |
|---|---|---|
| `metadata` | obj | `{protocol: "archijson", version: 0.1, type: "Geometry"}` |
| `type` | str | 本导出只产生 `"Prism"`(建筑/地块)与 `"Segments"`(道路) |
| `uuid` | str | 大写 UUID;嵌套 segments 的 uuid 是 `<uuid>-seg` 样式 |
| `matrix` | float[16] | 4×4 **列主序**矩阵。列 3(e12..e14)= 平移 = position;e10 = z 缩放 = Prism 高度。场景里被移动/旋转/缩放过的对象会同步在此 |
| `properties` | obj | 见 §3,语义全在 `properties.type` |
| `position` | `{x,y,z}` | 对象质心的世界坐标(米);被移动过的对象是移动后的值 |

## 3. properties.type 四类

| type | 元素类型 | properties 内容 | 几何字段 |
|---|---|---|---|
| `building` | Prism | `{showEdge, height, color, tags, type, osm, heightSource}` | `height`(米)+ `segments`(嵌套 Segments JSON,`closed=true`) |
| `block` | Prism | `{showEdge, type}` | `height` 恒为 **1**;`position.z` 恒为 **−1**(块体铺在 z∈[−1,0]) |
| `road` | Segments(顶层平铺) | `{showEdge, tags, type, osm}` | `size`(3)、`coordinates`、`filled:false`、`closed:false` |
| `bbox` | Segments(closed=true) | `{showEdge:false, type}` | 4 角开放环;图框边界,读入器作场地外部边界 |

- `color`:0xFFFFFF(16777215,有 height 标签)/ 0x336699(3368601,有 building:levels)/ 0x993322(10040098,都无)。只反映导出时刻的高度规则,不随手动改高更新——判定规则一律看 tags。
- `tags`:原样透传的 OSM 标签(name、building、building:levels、height、highway、width、oneway、layer、bridge、tunnel…)。道路宽度语义就在 `tags.width`(米,多数缺)。
- `osm`:新版导出写 `{type: 'way'|'relation', id}`,建筑/道路直连 OSM 与 .geojson;旧版无此字段。地块(block)是生成物,不写 osm。
- `heightSource`:新版导出写 `'osm'`(tags 定高)/ `'estimated'`(无标签,按 OSM id 播种预估)/ `'user'`(前端定高);旧版无此字段。

## 4. Segments 几何字段

| 字段 | 语义 |
|---|---|
| `size` | 坐标步长,恒为 3([x,y,z] 三元组平铺) |
| `coordinates` | float 平铺数组;坐标原点有两个时代变体,见下 |
| `filled` / `closed` | 道路恒 false / Prism 嵌套环恒 true |

**坐标原点变体**(判定法:看 `mean(coordinates)` ≈ 0 还是 ≈ position):

- **RAW**(早期导出,本技能两份真实参考都是):coordinates 就是世界坐标(米,原点=点击中心);position 恰好等于 coordinates 的均值——它是冗余的质心记录,不是需要叠加的平移。
- **CENTERED**(新版导出):coordinates 以质心为原点;世界坐标 =position + coordinates。

统一还原:`世界 = position + M线性 · (coord − mean(coord))`(两种变体、被移动过的对象都对,见 algorithms §2)。

## 5. 环与洞

- 建筑/地块环**首尾重复**(OSM closed way 习惯保留);道路 closed=false 不重复;图框环是 4 角开放环(读入器自动闭合)。
- 环串可能把外环与每个内环**首尾相接**拼成一条——一条坐标串里可能含多个闭合子环。读入器按“从起点找最近的重合点”切环,第一个是外环,落在内部的算洞。relation 建筑(带庭院的楼)与带洞地块都走这条形态。
- relation(multipolygon)建筑:新版收录,每个 outer 环导出一条 Prism(庭院 inner 环作为洞拼在其后),多条 Prism 共享同一个 `properties.osm.id`;旧版只收 way、relation 整体缺席。
- MultiPolygon 地块:新版逐面拆成多条 block 元素(旧版静默丢弃);非 Polygon(线)仍丢。
- 地块语义:由导出会话中**可见道路**围合的区域再内缩得到(道路可在会话里按类别过滤,内缩量可调)。所以地块边界 = 道路中心线围合再内缩,不代表地块红线。
- 图框边界环:新版作为 `properties.type='bbox'` 元素写入(通常在 geometryElements 首位);读入器入 `site.bbox_ring`,场地 graph 把它并入作外部边界,边界街区可以闭合。旧版导出无此元素,graph 边界街区保持开敞。

## 6. 高度语义(建筑)

高度按 tags 三档判定:

```
tags.height 有值          → 该值(米),规则 'height'
否则 tags.building:levels → 取整层数 × 3.3,规则 'levels'
否则                      → [10, 30) m 预估,规则 'random'
```

- 预估楼在真实导出中占比很高(参考文件 113 栋里 104 栋):中国城市 OSM 建筑普遍缺 height/levels 标签。这些高度按典型体量预估(即尚未在前端定高的楼),作为场地基底是正常工作方式。**新版预估高度可复现**:按元素 OSM id 播种的确定性伪随机,同一场地两次导出结果一致;旧版导出用真随机,两次导出这批楼的高会变,精细对比前建议替换为推敲值。
- 高度来源:新版导出每栋楼带 `properties.heightSource`(`'user'` / `'osm'` / `'estimated'`),来源是显式的,读入器直取,不猜。**在前端定义高度是预期流程**:导出的数据常已是改好的版本,解析一律以元素字段优先。
- 手动改高只发生在前端:改后 `heightSource='user'`,元素 `height` 与 `properties.height` 同步更新。**旧版导出没有标记**,读入器靠“元素值 ≠ tags 推得值”启发式报 `height_edited`;启发式只对无标记的导出运行。
- 元素 `height` 与 `matrix[10]` 一致(z 缩放);解析优先元素字段。

## 7. 单位与坐标系

- 全部单位**米**。
- 世界系:+x 东、+y 北、z 向上,原点 = 导出会话里用户点击的中心点。投影:`x = d·sin(bearing)`,`y = d·cos(bearing)`(bearing 从北顺时针)。
- 中心点经纬度:新版导出在 `properties.CENTER` 携带;旧版不在文件里。旧版的场地平移只是近似平移(恒向线方位角随原点变,站点尺度 ≤2 km 时二阶误差远小于整米量化),与 .geojson 配对只需解平移。
- 顶点径向误差 ≤0.5 m:导出端把顶点距离取整到米。同一次导出所有顶点共享这一误差场。

## 8. .geojson 导出(Overpass JSON,不是 RFC 7946)

```json
{
  "elements": [
    {"type": "way", "id": 123, "bounds": {...},
     "nodes": [...],                       // 旧版查询才有
     "geometry": [{"lat": 32.059, "lon": 118.786}, ...],
     "tags": {"building": "yes", ...}},
    {"type": "node", ...}                  // 仅旧版查询有;新版瘦身查询只有 way / relation
  ]
}
```

- 顶层字段两代有差:旧版 = Overpass 原始响应,带 `version` / `generator` / `osm3s`;新版 = 建筑、道路两条查询结果合并后的 `{"elements": [...]}`,只此一个字段。读入只看 `elements`。
- 内容 = 建筑(含 relation)+ 公路两部分查询结果(新版两查询并行,建筑在前道路在后;一部分失败也有数据)。
- 与 archijson 的对应关系:archijson 的建筑 = elements 里 `tags.building` 的 way 与 relation(新版;relation 的成员几何在 `members[].geometry`,role `outer`/`inner`),道路 = `tags.highway` 的 way。顺序不保证一致;新版 archijson 带 `properties.osm` 可直连,旧版 id 不在文件里,只能按形状/名称配对。
- 日期线索:元素里有 `nodes` = 旧版查询产物;只有 way = 瘦身查询;出现 relation = 带 relation 的新版建筑查询。

## 9. .obj 导出

- 标准 OBJ 文本,只含**建筑 + 地块**(道路不导出)。
- 坐标系与 archijson 相同(米,z 向上——注意 OBJ 常规是 y 向上,这个文件不是)。
- 用 trimesh / Blender 读;本技能不自带解析器。

## 10. 已知异常与容错清单

| 情况 | 导出端行为 | 读入器策略 |
|---|---|---|
| OSM relation(多轮廓楼) | 新版收录(每 outer 一条 Prism,洞拼接在其后);旧版丢弃 | 多环 Prism 自动切分,interiors 为洞 |
| 零长 / 双点 way | 照导 | `degenerate_ring` warning,几何置空 |
| MultiPolygon 地块 | 新版逐面拆成多条 block;旧版静默丢弃 | 每面一个 Block |
| 用户删除对象 | 从场景移除,导出不含 | 正常 |
| 用户移动/旋转/缩放 | matrix + position 更新 | 全仿射还原(坐标原点变体统一公式) |
| 用户改高 | 新版 `heightSource='user'` + 元素/properties.height 同步;旧版只改元素 height | 新版直取来源;旧版启发式 `height_edited` |
| 非 ANYPlace 的 archijson(其他应用的导出) | — | `not_anyplace_export` warning,继续解析 |
| 元素是 JSON 字符串 | — | json.loads 后照常 |
| 图框环 | 新版导出为 `properties.type='bbox'` 元素;旧版不导出 | 入 `site.bbox_ring`;graph 并入作外部边界(半边 `road_index=-1`) |
