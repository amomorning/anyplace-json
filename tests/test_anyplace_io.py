# -*- coding: utf-8 -*-
"""读入器单元测试:协议语义、坐标原点变体、高度规则、环切分、体检 issue。"""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import pytest
from shapely.geometry import Point

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import anyplace_io as aio  # noqa: E402
from make_sample import CENTER, build_elements, build_site_dict  # noqa: E402

SAMPLE = Path(__file__).resolve().parents[1] / "assets" / "sample-site.archijson"


# ── convert_to_xy 与 geolib 3.3.4(真 JS 跑出的黄金值)对账 ─────────────────

def test_convert_to_xy_matches_geolib_golden_values():
    golden = Path(__file__).parent / "golden_convert_xy.jsonl"
    for line in golden.read_text(encoding="utf-8").splitlines():
        g = json.loads(line)
        x, y = aio.convert_to_xy(g["center"], g["lat"], g["lon"])
        assert x == pytest.approx(g["x"], abs=1e-6)
        assert y == pytest.approx(g["y"], abs=1e-6)


def test_convert_to_xy_is_zero_at_center():
    assert aio.convert_to_xy(CENTER, CENTER[0], CENTER[1]) == (0.0, 0.0)


def test_distance_quantized_to_integer_meters():
    # geolib accuracy=1:任意两点的距离都取整到米
    d = aio.geolib_get_distance(32.0, 118.0, 32.0 + 3e-6, 118.0)
    assert isinstance(d, int)


def test_invert_convert_to_xy_roundtrip():
    """图像点反演后重投影与输入一致到 1e-6 m;但反演点与原始经纬度最多差 ~0.5 m
    (前向的整米量化不可逆,这是协议本身的极限,不是求解器误差)。"""
    for lat0, lon0 in [(32.0591143, 118.7860418), (32.0541, 118.7941),
                       (32.0619, 118.7842), (CENTER[0], CENTER[1])]:
        x, y = aio.convert_to_xy(CENTER, lat0, lon0)
        lat, lon = aio.invert_convert_to_xy(CENTER, x, y)
        # 反演点再前向:x,y 必须逐位复原(求解器精确)
        gx, gy = aio.convert_to_xy(CENTER, lat, lon)
        assert (gx, gy) == pytest.approx((x, y), abs=1e-5)
        # 反演点与原始经纬度的距离:整米量化极限 ≤ 0.55 m
        ex, ey = aio.convert_to_xy((lat, lon), lat0, lon0)
        assert math.hypot(ex, ey) <= 0.55


# ── 协议语义 ────────────────────────────────────────────────────────────────

@pytest.fixture(scope="module")
def site():
    return aio.load_site(SAMPLE)


def test_counts(site):
    # 5 栋有效建筑 + 1 栋退化;3 条路;2 块地;1 个未知类型
    assert len(site.buildings) == 6
    assert len(site.roads) == 3
    assert len(site.blocks) == 2
    assert len(site.other_elements) == 1


def test_height_rules_from_tags(site):
    rules = {b.name: b.rule for b in site.buildings if b.name}
    assert rules["样例大厦"] == "height"
    assert rules["六层住宅"] == "levels"
    assert "平移过的楼" in rules
    # 无标签的建筑归为 random(退化建筑带 height 标签 → height)
    assert sum(1 for b in site.buildings if b.rule == "random") == 1


def test_levels_times_33(site):
    b = next(b for b in site.buildings if b.name == "六层住宅")
    assert b.height_m == pytest.approx(19.8)
    assert b.levels == 6
    assert b.floors == 6
    assert b.gfa_m2 == pytest.approx(6 * b.footprint_area_m2)


def test_height_edited_issue(site):
    codes = {i.code for i in site.issues}
    assert "height_edited" in codes
    edited = next(b for b in site.buildings
                  if b.tags.get("height") == "10" and b.footprint_area_m2 > 0)
    assert edited.height_m == 15.5  # 元素高度优先于标签


def test_raw_variant_world_equals_coordinates(site):
    """RAW 变体:世界坐标 = 坐标本身(position 只是质心,不能叠加)。"""
    b = next(b for b in site.buildings if b.name == "样例大厦")
    idx = b.element_index
    el = site.raw["geometryElements"][idx]
    coords = el["segments"]["coordinates"]
    pos = el["position"]
    first_world = (b.polygon.exterior.coords[0][0], b.polygon.exterior.coords[0][1])
    assert first_world == pytest.approx((coords[0], coords[1]), abs=0.5)
    assert abs(pos["x"] - coords[0]) > 1  # position ≠ 第一个顶点 → 坐标没以原点为参考


def test_centered_variant_and_moved_object(site):
    """CENTERED 变体 + 场景平移:世界 = position + 坐标(质心化后)。"""
    b = next(b for b in site.buildings if b.name == "平移过的楼")
    # 定义:square(118.7880, 32.0582, 25, 25) 的质心,再平移 (10, 5)
    mlat = 1.0 / 111320.0
    mlon = 1.0 / (111320.0 * math.cos(math.radians(CENTER[0])))
    ex, ey = aio.convert_to_xy(CENTER, 32.0582 + 12.5 * mlat, 118.7880 + 12.5 * mlon)
    assert b.polygon.centroid.x == pytest.approx(ex + 10.0, abs=1.5)
    assert b.polygon.centroid.y == pytest.approx(ey + 5.0, abs=1.5)


def test_hole_concatenated_block(site):
    """JSTS 环拼接:单条 Segments 含外环+内环,读入器切分并还原 interior。"""
    codes = {i.code: i for i in site.issues}
    assert "hole_concatenated" in codes
    holed = [k for k in site.blocks if k.polygon.interiors]
    assert len(holed) == 1
    k = holed[0]
    assert len(k.polygon.interiors) == 1
    # 外环 50×40=2000,洞 20×15=300;整米量化下允许几个百分点误差
    assert k.area_m2 == pytest.approx(1700.0, rel=0.06)


def test_degenerate_building_flagged(site):
    deg = [b for b in site.buildings if b.footprint_area_m2 == 0.0]
    assert len(deg) == 1
    assert deg[0].polygon.is_empty


def test_unknown_element_type(site):
    assert site.other_elements[0]["type"] == "Cuboid"
    assert any(i.code == "unknown_element_type" for i in site.issues)


def test_not_anyplace_warning():
    d = build_site_dict()
    d["properties"] = {"VERSION": "1.0"}
    site = aio.load_site(d)
    assert any(i.code == "not_anyplace_export" for i in site.issues)


def test_load_from_path_string_and_dict(site):
    assert aio.load_site(str(SAMPLE)).properties == site.properties
    assert aio.load_site(SAMPLE.read_text(encoding="utf-8")).properties == site.properties


def test_ring_splitter_preserves_plain_rings():
    ring = [(0, 0), (10, 0), (10, 10), (0, 10), (0, 0)]
    assert aio.split_concat_rings(ring) == [ring]


def test_ring_splitter_concatenated():
    outer = [(0, 0), (40, 0), (40, 30), (0, 30), (0, 0)]
    hole = [(10, 10), (20, 10), (20, 20), (10, 20), (10, 10)]
    rings = aio.split_concat_rings(outer + hole)
    assert len(rings) == 2
    assert rings[0] == outer and rings[1] == hole


def test_matrix_affine_rotation():
    # 90° 旋转 + 平移:绕 z 转 90°(列主序 e0=cos, e1=sin, e4=-sin, e5=cos)
    c, s = 0.0, 1.0
    m = [c, s, 0, 0, -s, c, 0, 0, 0, 0, 1, 0, 5, 6, 0, 1]
    aff = aio._matrix_affine(m)
    pts = aio._apply_affine(aff, [(1, 0)])
    assert pts == [pytest.approx((5, 7))]  # (1,0)→(0,1)+(5,6)


def test_summarize_keys(site):
    s = aio.summarize(site)
    assert s["counts"]["buildings"] == 6
    assert s["height_rule"]["levels"] == 1
    assert s["road_length_by_class_m"]["primary"] == pytest.approx(851, abs=5)
    assert s["coverage"] is not None


def test_issues_levels(site):
    site = aio.load_site(SAMPLE)
    assert site.issue_codes("warning").keys() == {
        "degenerate_ring", "unknown_element_type", "random_heights"}
    assert "no_georeference" in site.issue_codes("info")
