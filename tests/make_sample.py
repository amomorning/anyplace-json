# -*- coding: utf-8 -*-
"""生成 assets/sample-site.archijson(合成样例,覆盖全部协议变体与边界情况)。

用法:uv run python tests/make_sample.py
产物同时被 tests/ 用作 fixture 工厂(make_elements / build_site_dict)。

坐标用 anyplace_io.convert_to_xy 从真实经纬度(南京市中心)投影得到,
与真实导出保持同一套口径。覆盖:

- RAW 变体(coordinates = 世界坐标,position = 质心)—— 2024 年部署版行为
- CENTERED 变体(coordinates 以质心为原点)—— archiweb-core 0.3.20 行为
- 三种高度规则(height 标签 / building:levels / 无标签随机)
- height_edited(导出后手动改高,**旧式无标记** → 启发式仍适用)、
  moved(场景里平移过的对象)、heightSource='user'(显式标记,启发式不再报)
- properties.osm(type/id)与 properties.heightSource(新版导出字段)
- 道路(RAW + CENTERED)、带洞地块(JSTS 环拼接)、relation 建筑外环+庭院洞、
  图框环(properties.type='bbox')、properties.CENTER、退化建筑、未知元素类型
"""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from anyplace_io import convert_to_xy  # noqa: E402

CENTER = (32.057978, 118.789040)

META = {"protocol": "archijson", "version": 0.1, "type": "Geometry"}


def matrix(z_scale: float = 1.0, tx: float = 0.0, ty: float = 0.0, tz: float = 0.0,
           xy_scale: float = 1.0) -> list[float]:
    """THREE.Matrix4 列主序(compose(position, identity, (s, s, z)))。"""
    return [xy_scale, 0, 0, 0,
            0, xy_scale, 0, 0,
            0, 0, z_scale, 0,
            tx, ty, tz, 1]


def ring_raw(center, lonlat_ring) -> list[float]:
    """RAW 变体:世界坐标平面数组 [x,y,z,...]。"""
    pts = [convert_to_xy(center, lat, lon) for lon, lat in lonlat_ring]
    out: list[float] = []
    for x, y in pts:
        out += [x, y, 0]
    return out


def mean2(coords: list[float], size: int = 3) -> tuple[float, float]:
    n = len(coords) // size
    return (sum(coords[i * size] for i in range(n)) / n,
            sum(coords[i * size + 1] for i in range(n)) / n)


def ring_centered(coords_raw: list[float]) -> list[float]:
    """CENTERED 变体:减去质心。"""
    cx, cy = mean2(coords_raw)
    out: list[float] = []
    for i in range(0, len(coords_raw), 3):
        out += [coords_raw[i] - cx, coords_raw[i + 1] - cy, 0]
    return out


def seg_raw(coords_raw: list[float], closed: bool, uuid: str, props: dict,
            etype: str = "Segments", size: int = 3) -> dict:
    """RAW 元素:coordinates 是世界坐标,position/matrix 取质心。"""
    cx, cy = mean2(coords_raw, size)
    el = {
        "metadata": dict(META),
        "type": etype,
        "uuid": uuid,
        "matrix": matrix(1.0, cx, cy, 0),
        "properties": props,
        "position": {"x": cx, "y": cy, "z": 0},
        "size": size,
        "coordinates": coords_raw,
        "filled": False,
        "closed": closed,
    }
    return el


def prism_raw(coords_raw: list[float], height: float, uuid: str, props: dict) -> dict:
    """RAW 建筑/地块:嵌套 segments 与顶层共用世界坐标。"""
    cx, cy = mean2(coords_raw)
    return {
        "metadata": dict(META),
        "type": "Prism",
        "uuid": uuid,
        "matrix": matrix(height, cx, cy, 0),
        "properties": props,
        "position": {"x": cx, "y": cy, "z": 0},
        "height": height,
        "segments": {
            "metadata": dict(META),
            "type": "Segments",
            "uuid": uuid + "-seg",
            "matrix": matrix(1.0, cx, cy, 0),
            "properties": {"showEdge": False},
            "position": {"x": cx, "y": cy, "z": 0},
            "size": 3,
            "coordinates": coords_raw,
            "filled": False,
            "closed": True,
        },
    }


def prism_centered(coords_raw: list[float], height: float, uuid: str, props: dict,
                   moved_by: tuple[float, float] = (0.0, 0.0)) -> dict:
    """CENTERED 建筑/地块:coordinates 以质心为原点,position = 质心 + 用户平移。"""
    cx, cy = mean2(coords_raw)
    px, py = cx + moved_by[0], cy + moved_by[1]
    return {
        "metadata": dict(META),
        "type": "Prism",
        "uuid": uuid,
        "matrix": matrix(height, px, py, 0),
        "properties": props,
        "position": {"x": px, "y": py, "z": 0},
        "height": height,
        "segments": {
            "metadata": dict(META),
            "type": "Segments",
            "uuid": uuid + "-seg",
            "matrix": matrix(1.0, px, py, 0),
            "properties": {"showEdge": False},
            "position": {"x": px, "y": py, "z": 0},
            "size": 3,
            "coordinates": ring_centered(coords_raw),
            "filled": False,
            "closed": True,
        },
    }


def seg_centered(coords_raw: list[float], closed: bool, uuid: str, props: dict) -> dict:
    cx, cy = mean2(coords_raw)
    return {
        "metadata": dict(META),
        "type": "Segments",
        "uuid": uuid,
        "matrix": matrix(1.0, cx, cy, 0),
        "properties": props,
        "position": {"x": cx, "y": cy, "z": 0},
        "size": 3,
        "coordinates": ring_centered(coords_raw),
        "filled": False,
        "closed": closed,
    }


# ---------------------------------------------------------------------------
# 合成地块(经纬度),围绕 CENTER 摆一个街区的量级
# ---------------------------------------------------------------------------

def square(lon: float, lat: float, w_m: float, h_m: float) -> list[tuple[float, float]]:
    """以 (lon, lat) 为西南角画矩形,米 → 度。返回闭合环(首尾重复)。"""
    mlat = 1.0 / 111320.0
    mlon = 1.0 / (111320.0 * math.cos(math.radians(CENTER[0])))
    ring = [(lon, lat), (lon + w_m * mlon, lat), (lon + w_m * mlon, lat + h_m * mlat),
            (lon, lat + h_m * mlat), (lon, lat)]
    return ring


def build_elements() -> list[dict]:
    els: list[dict] = []

    # 图框环:4 角开放环(closed=true),新版导出的第一个元素
    mlat = 1.0 / 111320.0
    mlon = 1.0 / (111320.0 * math.cos(math.radians(CENTER[0])))
    frame = [(CENTER[1] - 250 * mlon, CENTER[0] - 250 * mlat),
             (CENTER[1] + 250 * mlon, CENTER[0] - 250 * mlat),
             (CENTER[1] + 250 * mlon, CENTER[0] + 250 * mlat),
             (CENTER[1] - 250 * mlon, CENTER[0] + 250 * mlat)]
    els.append(seg_raw(ring_raw(CENTER, frame), True,
                       "F0000001-0000-0000-0000-000000000000",
                       {"showEdge": False, "type": "bbox"}))

    # 建筑 ×6:三种高度规则 + 编辑过(旧式无标记)+ 显式 user 定高 + relation 多环
    els.append(prism_raw(ring_raw(CENTER, square(118.7860, 32.0591, 44, 13)),
                         24.0, "A0000001-0000-0000-0000-000000000001",
                         {"showEdge": True, "height": 24.0, "color": 16777215,
                          "tags": {"name": "样例大厦", "building": "office", "height": "24"},
                          "type": "building",
                          "osm": {"type": "way", "id": 1001}, "heightSource": "osm"}))
    els.append(prism_raw(ring_raw(CENTER, square(118.7870, 32.0590, 20, 30)),
                         19.8, "A0000001-0000-0000-0000-000000000002",
                         {"showEdge": True, "height": 19.8, "color": 3368601,
                          "tags": {"name": "六层住宅", "building": "residential",
                                   "building:levels": "6"},
                          "type": "building",
                          "osm": {"type": "way", "id": 1002}, "heightSource": "osm"}))
    els.append(prism_raw(ring_raw(CENTER, square(118.7862, 32.0578, 15, 15)),
                         17.42, "A0000001-0000-0000-0000-000000000003",
                         {"showEdge": True, "height": 17.42, "color": 10040098,
                          "tags": {"building": "yes"},
                          "type": "building",
                          "osm": {"type": "way", "id": 1003},
                          "heightSource": "estimated"}))
    # 导出后手动改高:tags.height=10,元素高 15.5 → height_edited(启发式只给旧式无标记导出)
    els.append(prism_raw(ring_raw(CENTER, square(118.7850, 32.0580, 18, 12)),
                         15.5, "A0000001-0000-0000-0000-000000000004",
                         {"showEdge": True, "height": 15.5, "color": 16777215,
                          "tags": {"building": "yes", "height": "10"},
                          "type": "building"}))
    # CENTERED 变体 + 场景平移 (10, 5) + 显式 user 定高(tags 12 → 用户改成 16,
    # heightSource='user' 是显式标记,读入器不再报 height_edited)
    els.append(prism_centered(ring_raw(CENTER, square(118.7880, 32.0582, 25, 25)),
                              16.0, "A0000001-0000-0000-0000-000000000005",
                              {"showEdge": True, "height": 16.0, "color": 16777215,
                               "tags": {"name": "平移过的楼", "building": "commercial",
                                        "height": "12"},
                               "type": "building",
                               "osm": {"type": "way", "id": 1005},
                               "heightSource": "user"},
                              moved_by=(10.0, 5.0)))
    # relation 建筑(multipolygon):外环 + 庭院洞,JSTS 环拼接形态,与地块同构
    rel_outer = square(118.7915, 32.0565, 40, 30)
    rel_hole = square(118.7915 + 10 * mlon, 32.0565 + 8 * mlat, 15, 10)
    els.append(prism_centered(ring_raw(CENTER, rel_outer + rel_hole),
                              26.4, "A0000001-0000-0000-0000-000000000006",
                              {"showEdge": True, "height": 26.4, "color": 16777215,
                               "tags": {"name": "带庭院的楼", "building": "yes",
                                        "height": "26.4"},
                               "type": "building",
                               "osm": {"type": "relation", "id": 2001},
                               "heightSource": "osm"}))

    # 道路 ×3:RAW 两条 + CENTERED 一条(新版导出带 properties.osm)
    road_main = ring_raw(CENTER, [(118.7840, 32.0600), (118.7870, 32.0598),
                                  (118.7900, 32.0596), (118.7930, 32.0595)])
    road_main = [c for i, c in enumerate(road_main)]
    els.append(seg_raw(road_main, False, "B0000001-0000-0000-0000-000000000001",
                       {"showEdge": False,
                        "tags": {"highway": "primary", "name": "样例大道"}, "type": "road",
                        "osm": {"type": "way", "id": 3001}}))
    road_foot = ring_raw(CENTER, [(118.7865, 32.0588), (118.7866, 32.0575)])
    els.append(seg_raw(road_foot, False, "B0000001-0000-0000-0000-000000000002",
                       {"showEdge": False, "tags": {"highway": "footway"}, "type": "road",
                        "osm": {"type": "way", "id": 3002}}))
    road_res = ring_raw(CENTER, [(118.7885, 32.0595), (118.7886, 32.0586)])
    els.append(seg_centered(road_res, False, "B0000001-0000-0000-0000-000000000003",
                            {"showEdge": False, "tags": {"highway": "residential"},
                             "type": "road", "osm": {"type": "way", "id": 3003}}))

    # 地块 ×2:简单(RAW) + 带洞(CENTERED,JSTS 环拼接形态)
    els.append(prism_raw(ring_raw(CENTER, square(118.7855, 32.0586, 40, 35)),
                         1.0, "C0000001-0000-0000-0000-000000000001",
                         {"showEdge": True, "type": "block"}))
    outer = square(118.7890, 32.0575, 50, 40)
    mlat = 1.0 / 111320.0
    mlon = 1.0 / (111320.0 * math.cos(math.radians(CENTER[0])))
    hole = square(118.7890 + 15 * mlon, 32.0575 + 12.5 * mlat, 20, 15)  # 外环内 15,12.5 m 处
    concat = ring_raw(CENTER, outer + hole)  # 外环+内环首尾相接
    els.append(prism_centered(concat, 1.0, "C0000001-0000-0000-0000-000000000002",
                              {"showEdge": True, "type": "block"}))

    # 边界情况:退化建筑(2 点)、未知元素类型
    els.append(prism_raw(ring_raw(CENTER, [(118.7850, 32.0570), (118.7851, 32.0570),
                                           (118.7850, 32.0570)]),
                         10.0, "D0000001-0000-0000-0000-000000000001",
                         {"showEdge": True, "height": 10.0, "color": 16777215,
                          "tags": {"building": "yes", "height": "10"}, "type": "building"}))
    els.append({
        "metadata": dict(META), "type": "Cuboid",
        "uuid": "E0000001-0000-0000-0000-000000000001",
        "matrix": matrix(3.0, 0.0, 0.0, 0.0), "properties": {"type": "other"},
        "position": {"x": 0, "y": 0, "z": 0}, "width": 3, "depth": 3, "height": 3,
    })
    return els


def build_site_dict() -> dict:
    return {
        "geometryElements": build_elements(),
        "properties": {
            "VERSION": "1.0",
            "NAME": "ANY Place (source: OpenStreetMap) ArchiJSON Output",
            "DATE": "sample — 合成样例,非真实导出",
            "CENTER": {"lat": CENTER[0], "lon": CENTER[1]},
        },
    }


if __name__ == "__main__":
    out = Path(__file__).resolve().parents[1] / "assets" / "sample-site.archijson"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(build_site_dict(), ensure_ascii=False, indent=1),
                   encoding="utf-8")
    print(f"wrote {out} ({out.stat().st_size} bytes)")
