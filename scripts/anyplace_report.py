# -*- coding: utf-8 -*-
"""ANY Place 场地摘要与 PIPELINE 图元对照表。

本仓库面向生成设计:交付的是 shapely 通用几何(anyplace_io)+ 场地半边
graph(anyplace_graph),不做 GIS/图片文件输出。这里只保留人读摘要和
"每个数字用了什么图元与算法"的对照表(交互式 CLI 直接打印)。
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import anyplace_io as aio  # noqa: E402

# ---------------------------------------------------------------------------
# PIPELINE:每个数字用了什么图元与算法(交互式 CLI 直接打印)
# ---------------------------------------------------------------------------

PIPELINE = [
    ("count/length", "geometryElements[] 按 properties.type 分拣 building/road/block"),
    ("footprint", "Point(position) + Matrix4 线性部分 ⊕ (coordinates − mean(coordinates))"
                  " → Polygon;RAW/CENTERED 两种坐标原点变体统一还原"),
    ("ring split", "JSTS Polygon.getCoordinates() 把外环与内环拼接导出 → 逐环扫描切分"
                   " → 外环 + interior"),
    ("height rule", "tags.height 有值用标签;building:levels 有值取整层数 × 3.3;"
                    "皆无 → 按 [10,30) 预估(尚未在前端定高;新版导出按 OSM id 播种,可复现)"),
    ("area", "shapely Polygon.area(米²),顶点带 ≤0.5 m 整米量化误差"),
    ("GFA", "floors × footprint;floors = levels(精确)或 round(height/3.3)(估计)"),
    ("road length", "LineString.length(中心线,数据无宽度)"),
    ("georeference", "与 .geojson(Overpass JSON)配对:质心均值差给初始平移 →"
                     " 贪心最近邻(同名优先)→ 平移最小二乘 → invert_convert_to_xy 反演中心"),
    ("graph snap", "道路中心线端点聚类吸附(默认 1 m)+ 交叉处平面化切分 → 节点/边"),
    ("graph faces", "半边结构:节点出边按方位角 CCW 排序(旋转系统),"
                    "next(h) = σ_prev(twin(h)) 环游提取面(街区)"),
    ("graph attach", "建筑/地块 representative_point 落入最小包含面 →"
                     " 每面占地/GFA/覆盖率/容积率"),
]


def format_summary(site: "aio.Site") -> str:
    """summarize() 的人读版摘要表。"""
    s = aio.summarize(site)
    lines: list[str] = []
    p = s["properties"]
    lines.append(f"文件: {p.get('NAME', '?')}  v{p.get('VERSION', '?')}  {p.get('DATE', '')}")
    c = s["counts"]
    lines.append(f"建筑 {c['buildings']}  道路 {c['roads']}  地块 {c['blocks']}"
                 + (f"  其他 {c['other']}" if c["other"] else ""))
    hr = s["height_rule"]
    lines.append(f"高度规则: 标高 {hr['height']}  层数×3.3 {hr['levels']}"
                 f"  预估 {hr['random']}"
                 + ("   ← 预估楼 = 尚未在前端定高,涉及高度的结论按口径分开" if hr["random"] else ""))
    hs = s["height_source"]
    if hs["user"] or hs["osm"] or hs["estimated"]:
        # 新版导出带 properties.heightSource,高度来源是显式的
        lines.append(f"高度来源: 用户定高 {hs['user']}  OSM 标签 {hs['osm']}"
                     f"  预估 {hs['estimated']}"
                     + (f"(旧式无标记 {hs['unmarked']})" if hs["unmarked"] else ""))
    hm = s["heights_m"]
    if hm["max"] is not None:
        lines.append(f"高度: {hm['min']:.1f} – {hm['max']:.1f} m")
    lines.append(f"建筑占地合计: {s['footprint_area_m2']:.0f} m²")
    lines.append(f"建筑面积(估计 GFA): {s['gfa_est_m2']:.0f} m²")
    if s["block_area_m2"]:
        lines.append(f"地块面积合计: {s['block_area_m2']:.0f} m²"
                     + (f"  建筑覆盖率 {s['coverage']*100:.1f}%" if s["coverage"] else ""))
    lines.append(f"道路中心线总长: {s['road_length_m']:.0f} m")
    for hw, ln in list(s["road_length_by_class_m"].items())[:6]:
        lines.append(f"    {hw:<14} {ln:8.0f} m")
    if s["issues"]:
        lines.append("提示:")
        for code, n in s["issues"].items():
            lines.append(f"    {code} ×{n}")
    return "\n".join(lines)
