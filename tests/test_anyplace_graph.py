# -*- coding: utf-8 -*-
"""场地 graph(半边结构)测试:拓扑构造、面环游、挂接、不变量、真实文件回归。"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from shapely.geometry import LineString, Polygon

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import anyplace_graph as ag  # noqa: E402
import anyplace_io as aio  # noqa: E402

ASSETS = Path(__file__).resolve().parents[1] / "assets"
REF = ASSETS / "reference-nanjing.archijson"
SAMPLE = ASSETS / "sample-site.archijson"


# ── fixture 工厂:直接用数据模型搭 Site(免走 JSON) ─────────────────────────

def mk_site(roads, buildings=(), blocks=()) -> aio.Site:
    site = aio.Site(properties={"NAME": aio.EXPORT_NAME, "VERSION": "1.0"})
    for cs in roads:
        line = LineString(cs)
        site.roads.append(aio.Road(line, "residential", {}, None, line.length))
    for ring in buildings:
        poly = Polygon(ring)
        site.buildings.append(aio.Building(poly, 10.0, "height", None, None,
                                           {}, None, poly.area))
    for ring in blocks:
        poly = Polygon(ring)
        site.blocks.append(aio.Block(poly, poly.area))
    return site


def check_invariants(g):
    errs = g.invariant_check()
    assert errs == [], f"半边不变量被破坏: {errs}"


# ── 拓扑构造 ────────────────────────────────────────────────────────────────

def test_triangle_single_block():
    site = mk_site([[(0, 0), (10, 0)], [(10, 0), (0, 10)], [(0, 10), (0, 0)]])
    g = ag.build_site_graph(site)
    check_invariants(g)
    s = g.summarize()
    assert s["nodes"] == 3 and s["edges"] == 3 and s["halfedges"] == 6
    assert s["faces_bounded"] == 1 and s["faces_outer"] == 1
    assert s["components"] == 1
    face = next(f for f in g.faces if not f.is_outer)
    assert face.area_m2 == pytest.approx(50.0)   # 直角三角形 10×10 的一半
    # 面环游是 CCW:polygon 有面积;twins 互指由不变量覆盖


def test_t_junction_splits_through_road():
    site = mk_site([[(0, 0), (20, 0)], [(10, -10), (10, 0)]])
    g = ag.build_site_graph(site)
    check_invariants(g)
    s = g.summarize()
    assert s["nodes"] == 4          # (0,0) (20,0) (10,-10) (10,0)
    assert s["edges"] == 3          # 横路被竖路端点切成两段
    assert s["faces_bounded"] == 0  # 树形路网无环路
    assert s["dangling_nodes"] == 3  # 三个叶子端头都是悬空端


def test_grid_four_blocks_with_attachment():
    roads = [[(0, 0), (20, 0)], [(0, 10), (20, 10)], [(0, 20), (20, 20)],
             [(0, 0), (0, 20)], [(10, 0), (10, 20)], [(20, 0), (20, 20)]]
    blds = []
    for ox in (0, 10):
        for oy in (0, 10):
            blds.append([(ox + 2.5, oy + 2.5), (ox + 7.5, oy + 2.5),
                         (ox + 7.5, oy + 7.5), (ox + 2.5, oy + 7.5),
                         (ox + 2.5, oy + 2.5)])
    blks = []
    for ox in (0, 10):
        for oy in (0, 10):
            blks.append([(ox + 0.5, oy + 0.5), (ox + 9.5, oy + 0.5),
                         (ox + 9.5, oy + 9.5), (ox + 0.5, oy + 9.5),
                         (ox + 0.5, oy + 0.5)])
    site = mk_site(roads, blds, blks)
    g = ag.build_site_graph(site)
    check_invariants(g)
    s = g.summarize()
    assert s["nodes"] == 9 and s["edges"] == 12
    assert s["faces_bounded"] == 4 and s["faces_outer"] == 1
    assert s["buildings_assigned"] == 4 and s["blocks_assigned"] == 4
    st = g.face_stats(g.building_face[0])
    assert st["area_m2"] == pytest.approx(100.0)
    assert st["n_buildings"] == 1 and st["n_blocks"] == 1
    assert st["coverage"] == pytest.approx(0.25)          # 25 / 100
    assert st["far"] == pytest.approx(0.75)               # 3 层 × 25 / 100
    # 逐点查询
    fid = g.face_at(5.0, 5.0)
    assert fid == g.building_face[0]


def test_dangling_spur_folds_back_into_face():
    roads = [[(0, 0), (10, 0)], [(10, 0), (0, 10)], [(0, 10), (0, 0)],
             [(10, 0), (15, 5)]]   # 三角形 + 死胡同
    site = mk_site(roads)
    g = ag.build_site_graph(site)
    check_invariants(g)
    s = g.summarize()
    assert s["faces_bounded"] == 1
    face = next(f for f in g.faces if not f.is_outer)
    assert face.area_m2 == pytest.approx(50.0)   # 死胡同不占面积,环游折返
    assert s["dangling_nodes"] == 1
    spur = [h for h in g.halfedges if h.line.length == pytest.approx(7.0710678, rel=1e-3)]
    assert len(spur) == 2
    # 死胡同在三角形外:两侧同面(环游折返),且属外部面
    assert spur[0].face == spur[1].face
    assert g.faces[spur[0].face].is_outer


def test_self_loop_ring_road():
    site = mk_site([[(0, 0), (10, 0), (10, 10), (0, 10), (0, 0)]])
    g = ag.build_site_graph(site)
    check_invariants(g)
    s = g.summarize()
    assert s["nodes"] == 1 and s["edges"] == 1 and s["self_loops"] == 1
    assert s["faces_bounded"] == 1
    face = next(f for f in g.faces if not f.is_outer)
    assert face.area_m2 == pytest.approx(100.0)


def test_nested_components_hole():
    roads = [[(0, 0), (100, 0), (100, 100), (0, 100), (0, 0)],      # 外环
             [(40, 40), (60, 40), (60, 60), (40, 60), (40, 40)]]    # 内环(独立分量)
    site = mk_site(roads,
                   buildings=[[(50, 50), (55, 50), (55, 55), (50, 55), (50, 50)],
                              [(15, 45), (25, 45), (25, 55), (15, 55), (15, 45)]])
    g = ag.build_site_graph(site)
    check_invariants(g)
    s = g.summarize()
    assert s["components"] == 2
    assert s["faces_bounded"] == 2 and s["faces_outer"] == 2
    inner = g.faces[g.face_at(52, 52)]
    annulus = g.faces[g.face_at(20, 50)]
    assert inner.area_m2 == pytest.approx(400.0)
    assert annulus.area_m2 == pytest.approx(9600.0)   # 外环面扣除内环洞
    assert len(annulus.polygon.interiors) == 1        # 嵌套分量的外部环成了洞


def test_snapping_merges_nearby_endpoints():
    roads = [[(0, 0), (9.6, 0)], [(10, 0.4), (0, 10)], [(0, 10), (0, 0)]]
    site = mk_site(roads)
    g = ag.build_site_graph(site, snap_tol=1.0)   # 端点相距 ~0.57 m → 吸附
    check_invariants(g)
    assert g.summarize()["faces_bounded"] == 1    # 三角形闭合
    assert 45 < next(f for f in g.faces if not f.is_outer).area_m2 < 53
    g_open = ag.build_site_graph(site, snap_tol=0.1)   # 不吸附 → 开链
    assert g_open.summarize()["faces_bounded"] == 0


def test_crossing_planarized():
    site = mk_site([[(0, 5), (20, 5)], [(5, 0), (5, 10)]])
    g = ag.build_site_graph(site)
    check_invariants(g)
    s = g.summarize()
    assert s["nodes"] == 5        # 4 端点 + 交叉点
    assert s["edges"] == 4
    assert s["faces_bounded"] == 0
    assert s["crossing_splits"] >= 1


def test_bbox_ring_closes_boundary_faces():
    """新版导出携带图框环:并入作外部边界后,边界街区可以闭合(旧文件开敞的痛点)。"""
    # 两条竖路,端点落在图框上下边(距 ≤ 吸附容差,投影切分)
    site = mk_site([[(2, 0), (2, 10)], [(20, 0), (20, 10)]])
    site.bbox_ring = Polygon([(0, 0), (30, 0), (30, 10), (0, 10)])
    site.buildings.append(
        aio.Building(Polygon([(5, 4), (8, 4), (8, 6), (5, 6)]), 10.0,
                     "height", None, None, {}, None, 6.0))
    g = ag.build_site_graph(site)
    check_invariants(g)
    s = g.summarize()
    # 竖路把图框切成三条竖带面;中部带的建筑可挂接
    assert s["faces_bounded"] == 3
    assert s["buildings_assigned"] == 1
    assert any(c == "bbox_boundary" for c, _ in g.issues)
    # 图框边对应的半边 road_index = -1(不是普通道路)
    bbox_edges = [h for h in g.halfedges if h.road_index == -1]
    assert bbox_edges, "图框边应出现在半边里"

    # 无图框:同样的路网不闭合 → 无有界面,建筑挂不上
    site2 = mk_site([[(2, 0), (2, 10)], [(20, 0), (20, 10)]])
    g2 = ag.build_site_graph(site2)
    assert g2.summarize()["faces_bounded"] == 0
    assert g2.unassigned_buildings == []   # 无建筑时不误报


def test_bbox_ring_ignored_when_empty():
    site = mk_site([[(0, 0), (10, 0)], [(10, 0), (0, 10)], [(0, 10), (0, 0)]])
    from shapely.geometry import Polygon as _P
    site.bbox_ring = _P()          # 空环不并入,行为等同无环
    g = ag.build_site_graph(site)
    check_invariants(g)
    assert g.summarize()["faces_bounded"] == 1
    assert not any(c == "bbox_boundary" for c, _ in g.issues)


# ── 真实文件回归(南京玄武区) ───────────────────────────────────────────────

@pytest.fixture(scope="module")
def ref_site():
    return aio.load_site(REF)


def test_reference_graph(ref_site):
    g = ag.build_site_graph(ref_site)
    check_invariants(g)
    s = g.summarize()
    assert s["halfedges"] == 2 * s["edges"]
    # 哨兵数字(与 test_reference_parity 同一角色):算法或协议变了会在这里暴露。
    # 19 个闭合面少于 50 块地块是数据本性:导出端 polygonize 时还用了 bbox
    # 边界环,而 archijson 不含 bbox,边界街块无法闭合。
    assert s["nodes"] == 144 and s["edges"] == 177
    assert s["faces_bounded"] == 19 and s["faces_outer"] == 12
    assert s["components"] == 8
    # 一半建筑落在闭合街区内(其余在开敞边界侧,属正常)
    assert s["buildings_assigned"] == 56 and s["blocks_assigned"] == 26
    assert 0 < s["coverage_faces"] < 0.5


def test_reference_graph_summary_text(ref_site):
    from anyplace_graph import build_site_graph, format_summary
    text = format_summary(build_site_graph(ref_site))
    assert "半边" in text and "街区" in text and "挂接" in text


def test_sample_site_graph_smoke():
    g = ag.build_site_graph(aio.load_site(SAMPLE))
    check_invariants(g)
    assert g.summarize()["edges"] >= 1


# ── 通用几何回写(生成设计闭环) ─────────────────────────────────────────────

def test_roundtrip_polygon_to_archijson(tmp_path):
    poly = Polygon([(0, 0), (20, 0), (20, 10), (0, 10)])
    el = aio.element_from_polygon(poly, 12.0, {"building": "yes", "height": "12"})
    out = aio.save_archijson(tmp_path / "gen.archijson", [el])
    site = aio.load_site(out)
    assert len(site.buildings) == 1
    b = site.buildings[0]
    assert b.height_m == 12.0
    assert b.rule == "height"
    assert b.polygon.area == pytest.approx(poly.area)
    assert b.polygon.centroid.distance(poly.centroid) < 1e-6
    assert site.issue_codes().get("random_heights") is None


def test_roundtrip_polygon_with_osm_and_height_source(tmp_path):
    """回写可携带 osm/heightSource:显式来源免启发式。"""
    poly = Polygon([(0, 0), (20, 0), (20, 10), (0, 10)])
    el = aio.element_from_polygon(poly, 12.0, {"building": "yes", "height": "12"},
                                  osm={"type": "way", "id": 42},
                                  height_source="user")
    site = aio.load_site(aio.dump_archijson([el]))
    b = site.buildings[0]
    assert (b.osm_type, b.osm_id) == ("way", 42)
    assert b.height_source == "user"
    assert site.issue_codes().get("height_edited") is None


def test_roundtrip_linestring_to_archijson(tmp_path):
    line = LineString([(0, 0), (10, 0), (10, 8)])
    el = aio.element_from_linestring(line, {"highway": "residential"})
    site = aio.load_site(aio.dump_archijson([el]))
    assert len(site.roads) == 1
    r = site.roads[0]
    assert r.highway == "residential"
    assert r.line.length == pytest.approx(line.length)
    assert list(r.line.coords) == list(line.coords)


def test_center_forward_compat():
    """作者在导出端加 properties.CENTER 后:免配对直取中心点。"""
    data = {"geometryElements": [],
            "properties": {"NAME": aio.EXPORT_NAME, "VERSION": "1.0",
                           "CENTER": {"lat": 32.05, "lon": 118.78}}}
    site = aio.load_site(data)
    assert site.center == (32.05, 118.78)
    assert site.issue_codes().get("center_from_export") == 1
    assert site.issue_codes().get("no_georeference") is None
    g = aio.georeference(site, {})
    assert g["center"] == (32.05, 118.78)
    assert g["source"] == "export"
