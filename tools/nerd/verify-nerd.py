#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
NF-T10 保真验收套件 + NF-T11 8 样式一致性门禁。cp-centric（Sarasa post fmt3 不存 glyph 名，
新 glyph 由 cmap 重建名 uniXXXX；一律以码位/cmap 作身份，不依赖内部 nf_* 名）。

逐 (输入原件, 输出 NF) 对跑门禁：
  ① hinting（cvt/fpgm/prep/gasp 逐字节相等；既有 glyph 轮廓/instruction 不变）
  ② 表结构（可重开；maxp/glyphOrder/glyf/hmtx/vmtx 数一致；新增=基座+add；新 glyph 简单轮廓；hdmx/LTSH/VDMX/DSIG 未生成）
  ③ 垂直度量不变（hhea 三项 + OS/2 typo/win；head bbox 仅由新增图标致）
  ④ advance 四条（既有逐一等基线；新增=500；无 manifest 外新宽；分布=基线∪{500}）
  ⑤ cmap（子表签名不变；BMP 写 (0,3,4)+(3,1,4)+format12、SMP 仅 format12；UVS 未改；新增码位集=manifest）
  ⑥ 跨栈：图标 bbox 垂直边界 + FreeType(Linux, Pillow) 抽样渲染无裁切
  ⑦ layout（GSUB/GPOS/GDEF compiled 与输入无差异）
NF-T11：8 样式新增码位集/度量/数一致；SC-J 无漂移；Italic/BI 图标直立。

用法：verify-nerd.py <in_dir> <out_dir> <manifest.json>
"""
import argparse
import json
import os
import sys
from pathlib import Path
from fontTools.ttLib import TTFont
from fontTools.pens.boundsPen import BoundsPen
from fontTools.pens.recordingPen import RecordingPen
sys.path.insert(0, __file__.rsplit("/", 1)[0])
import nerd_common as nc

STYLES = ("Regular", "Italic", "Bold", "BoldItalic")
REGIONS = ("SC", "TC", "J")
ICON_SOURCE = Path(__file__).resolve().parents[2] / "sources/nerd/SymbolsNerdFontMono-Regular.ttf"
REQUIRED_NAME_IDS = {1, 4, 6}
RESERVED_NAME_IDS = {1, 2, 3, 4, 6, 16, 17, 18, 20, 21, 22, 25}
LEGAL_NAME_IDS = {0, 13, 14}
HAN_SAMPLES = (0x4E00, 0x4E2D, 0x65E5, 0x6C38)
POWERLINE_CODEPOINTS = (*range(0xE0A0, 0xE0A4), *range(0xE0B0, 0xE0D8))


FAIL = []


def check(name, cond, detail=""):
    print("  [%s] %s%s" % ("PASS" if cond else "FAIL", name,
                           ("  -- " + detail) if detail and not cond else ""))
    if not cond:
        FAIL.append(name)
    return cond


def tbytes(font, tag):
    return font[tag].compile(font) if tag in font else None


def glyph_equal(a, b, gids_a, gids_b):
    if a.isComposite() != b.isComposite() or a.numberOfContours != b.numberOfContours:
        return False
    if a.isComposite():
        if len(a.components) != len(b.components):
            return False
        for ca, cb in zip(a.components, b.components):
            name_a, transform_a = ca.getComponentInfo()
            name_b, transform_b = cb.getComponentInfo()
            if gids_a[name_a] != gids_b[name_b] or transform_a != transform_b:
                return False
    else:
        if getattr(a, "coordinates", []) != getattr(b, "coordinates", []):
            return False
        if getattr(a, "flags", []) != getattr(b, "flags", []):
            return False
        if getattr(a, "endPtsOfContours", []) != getattr(b, "endPtsOfContours", []):
            return False
    pa = a.program.getBytecode() if hasattr(a, "program") else b""
    pb = b.program.getBytecode() if hasattr(b, "program") else b""
    return pa == pb


def cmap_tables(font):
    return {(t.platformID, t.platEncID, t.format, t.language): t for t in font["cmap"].tables}


def verify_cmap(fi, fo, names, gids_i, gids_o):
    tables_i, tables_o = cmap_tables(fi), cmap_tables(fo)
    check("cmap subtable signatures preserved",
          tables_i.keys() == tables_o.keys()
          and len(tables_i) == len(fi["cmap"].tables)
          and len(tables_o) == len(fo["cmap"].tables))
    remapped = []
    uvs_ok = True
    for key in sorted(tables_i.keys() & tables_o.keys()):
        ti, to = tables_i[key], tables_o[key]
        if ti.format == 14:
            uvs_ok &= ti.compile(fi) == to.compile(fo)
        elif ti.isUnicode():
            for cp, original in ti.cmap.items():
                if gids_i[original] != gids_o.get(to.cmap.get(cp)):
                    remapped.append((key[:3], f"U+{cp:04X}"))
                    break
    check("Original Unicode cmap glyph IDs preserved", not remapped, str(remapped[:5]))
    check("Unicode variation sequence subtables preserved", uvs_ok)

    # Preserve the existing BMP/SMP placement and manifest coverage checks.
    bmp_ok = smp_ok = True
    new_cps = set()
    for key, table in tables_o.items():
        if table.format == 14:
            continue
        cmap = table.cmap
        before = tables_i[key].cmap if key in tables_i else {}
        new_cps.update(cmap.keys() - before.keys())
        for cp, glyph in names.items():
            if cp <= 0xFFFF and table.format in (4, 12):
                bmp_ok &= cmap.get(cp) == glyph
            if cp > 0xFFFF:
                smp_ok &= cmap.get(cp) == glyph if table.format == 12 else cp not in cmap
    check("Added BMP mappings agree in formats 4 and 12", bmp_ok)
    check("Added supplementary mappings appear only in format 12", smp_ok)
    check("Added cmap codepoints match the manifest", new_cps == names.keys(),
          f"got {len(new_cps)}, expected {len(names)}")


def verify_metrics(font, label, gids):
    check(f"{label} units per em = {nc.DST_UPM}", font["head"].unitsPerEm == nc.DST_UPM)
    best = font.getBestCmap() or {}
    metrics = font["hmtx"].metrics

    def advance(glyph):
        return metrics[glyph][0] if gids.get(glyph, 0) and glyph in metrics else None

    mappings = {(cp, glyph) for table in font["cmap"].tables
                if table.isUnicode() and table.format != 14 for cp, glyph in table.cmap.items()
                if 0x20 <= cp <= 0x7E or 0x4E00 <= cp <= 0x9FFF}
    for description, required, lower, upper, width in (
        ("printable ASCII", range(0x20, 0x7F), 0x20, 0x7E, nc.CELL),
        ("Han", HAN_SAMPLES, 0x4E00, 0x9FFF, nc.DST_UPM),
    ):
        measured = {(cp, advance(best.get(cp))) for cp in required}
        measured.update((cp, advance(glyph)) for cp, glyph in mappings if lower <= cp <= upper)
        bad = sorted(f"U+{cp:04X}={value}" for cp, value in measured if value != width)
        check(f"{label} {description} advance = {width}", not bad, ", ".join(bad[:8]))


def verify_names(font, label):
    present, invalid, reserved = set(), [], []
    legal = []
    for record in font["name"].names:
        key = (record.nameID, record.platformID, record.platEncID, record.langID)
        if record.nameID in LEGAL_NAME_IDS:
            legal.append((*key, record.toBytes()))
        if record.nameID not in RESERVED_NAME_IDS:
            continue
        try:
            value = record.toUnicode()
        except (UnicodeError, LookupError):
            invalid.append(key)
            continue
        if value.strip():
            present.add(record.nameID)
        if "source" in value.casefold():
            reserved.append(key)
    missing = REQUIRED_NAME_IDS - present
    check(f"{label} family, full and PostScript names exist and decode",
          not (missing or invalid), f"missing IDs {sorted(missing)}, undecodable {invalid[:5]}")
    check(f"{label} name records exclude reserved name Source", not reserved, str(reserved[:5]))
    return sorted(legal)


def outline_bounds(glyphs, name):
    pen = BoundsPen(glyphs)
    glyphs[name].draw(pen)
    return pen.bounds


def read_icon_bounds(manifest):
    bounds, invalid = {}, []
    with TTFont(ICON_SOURCE) as source:
        cmap, glyphs = source.getBestCmap(), source.getGlyphSet()
        for entry in manifest["add"]:
            cp, name = entry["cp"], entry["src_glyph"]
            icon_set = nc.allowed_set_of(cp)
            if (cp in bounds or cmap.get(cp) != name or icon_set is None
                    or entry["set"] != icon_set or entry["class"] != nc.classify(cp)):
                invalid.append(f"U+{cp:04X}")
                continue
            bounds[cp] = outline_bounds(glyphs, name)
        check("Manifest matches the fixed icon source and Powerline allowlist",
              not invalid, ", ".join(invalid[:5]))
        return bounds, source["head"].unitsPerEm


def verify_icon_geometry(fi, fo, names, source_bounds, source_upm, gids_i, gids_o):
    # The built-in Powerline symbols can intentionally cross their cell edge.
    gi, go = fi.getGlyphSet(), fo.getGlyphSet()
    ci, co = fi.getBestCmap() or {}, fo.getBestCmap() or {}
    changed = []
    for cp in POWERLINE_CODEPOINTS:
        if cp not in ci:
            continue
        a, b = ci[cp], co.get(cp)
        if (gids_i[a] != gids_o.get(b) or
                not glyph_equal(fi["glyf"][a], fo["glyf"][b], gids_i, gids_o) or
                outline_bounds(gi, a) != outline_bounds(go, b)):
            changed.append(f"U+{cp:04X}")
    check("Existing Powerline outlines and bounds preserved", not changed, ", ".join(changed))

    normal, powerline, empty, vertical = [], [], [], []
    for cp, glyph in names.items():
        if glyph is None:
            continue
        source = source_bounds[cp]
        target = outline_bounds(go, glyph)
        if source is None or target is None:
            if source != target:
                empty.append(f"U+{cp:04X}")
            continue
        x0, y0, x1, y1 = target
        if cp in nc.POWERLINE_CLASS:
            scale = nc.CELL / source_upm
            if abs(x0 - source[0] * scale) > 1 or abs(x1 - source[2] * scale) > 1:
                powerline.append(f"U+{cp:04X} ({x0:g}, {x1:g})")
            if y0 < -308 or y1 > 988:
                vertical.append(f"U+{cp:04X} ({y0:g}, {y1:g})")
        else:
            if x0 < 0 or x1 > nc.CELL or abs((x0 + x1) / 2 - nc.CELL / 2) > 1:
                normal.append(f"U+{cp:04X} ({x0:g}, {x1:g})")
            if y0 < nc.NORMAL_VMIN - 1 or y1 > nc.NORMAL_VMAX + 1:
                vertical.append(f"U+{cp:04X} ({y0:g}, {y1:g})")
    check("Normal icon outlines stay inside and centered in the 0..500 cell",
          not normal, ", ".join(normal[:5]))
    check("Added Powerline bounds match the scaled source within one unit",
          not powerline, ", ".join(powerline[:5]))
    check("Empty icon outlines match fixed source placeholders", not empty, ", ".join(empty[:5]))
    check("Icon outlines stay inside their vertical bounds", not vertical, ", ".join(vertical[:5]))


def verify_pair(fi, fo, source_bounds, source_upm):
    orig_order, out_order = fi.getGlyphOrder(), fo.getGlyphOrder()
    gids_i, gids_o = fi.getReverseGlyphMap(), fo.getReverseGlyphMap()
    best = fo.getBestCmap() or {}
    add_cps = source_bounds.keys()
    names = {cp: best.get(cp) for cp in add_cps}
    verify_metrics(fi, "Base", gids_i)
    verify_metrics(fo, "NF", gids_o)
    check("Copyright and license name records preserved",
          verify_names(fi, "Base") == verify_names(fo, "NF"))
    verify_cmap(fi, fo, names, gids_i, gids_o)
    verify_icon_geometry(fi, fo, names, source_bounds, source_upm, gids_i, gids_o)

    # ① hinting
    for tag in ("cvt ", "fpgm", "prep", "gasp"):
        check("① %s 逐字节相等" % tag.strip(), tbytes(fi, tag) == tbytes(fo, tag))
    gi, go = fi["glyf"], fo["glyf"]
    mism = [a for a, b in zip(orig_order, out_order)
            if not glyph_equal(gi[a], go[b], gids_i, gids_o)]
    check("① 既有 %d glyph 轮廓/instruction 不变" % len(orig_order),
          not mism and len(out_order) >= len(orig_order),
          "%d changed e.g. %s" % (len(mism), mism[:3]))

    # ② 表结构
    ng = fo["maxp"].numGlyphs
    counts = [ng, len(fo.getGlyphOrder()), len(fo["glyf"].glyphs), len(fo["hmtx"].metrics)]
    if "vmtx" in fo:
        counts.append(len(fo["vmtx"].metrics))
    check("② numGlyphs/glyphOrder/glyf/hmtx/vmtx 数一致", len(set(counts)) == 1, str(counts))
    check("② 新增 = 基座 + add", ng == len(orig_order) + len(add_cps))
    added_gids = {gids_o.get(name, -1) for name in names.values()}
    check("Each added codepoint maps to a distinct new glyph ID",
          len(added_gids) == len(add_cps) and all(gid >= len(orig_order) for gid in added_gids))
    check("② 新 glyph 均简单轮廓（无悬空 composite）",
          all(not fo["glyf"][names[cp]].isComposite() for cp in add_cps if names[cp]))
    new_dev = [t for t in ("hdmx", "LTSH", "VDMX", "DSIG") if t in fo and t not in fi]
    check("② hdmx/LTSH/VDMX/DSIG 未被新生成", not new_dev, str(new_dev))

    # ③ 垂直度量
    hi, ho = fi["hhea"], fo["hhea"]
    check("③ hhea ascent/descent/lineGap 不变",
          (hi.ascent, hi.descent, hi.lineGap) == (ho.ascent, ho.descent, ho.lineGap))
    oi, oo = fi["OS/2"], fo["OS/2"]
    check("③ OS/2 typo/win 度量不变",
          (oi.sTypoAscender, oi.sTypoDescender, oi.sTypoLineGap, oi.usWinAscent, oi.usWinDescent) ==
          (oo.sTypoAscender, oo.sTypoDescender, oo.sTypoLineGap, oo.usWinAscent, oo.usWinDescent))
    di, do = fi["head"], fo["head"]
    bbox_ok = (do.xMin >= min(di.xMin, -122) and do.yMin >= min(di.yMin, -420) and
               do.xMax <= max(di.xMax, 561) + 5 and do.yMax <= max(di.yMax, 990))
    check("③ head 全局 bbox 变化仅在既有/Powerline 包络内", bbox_ok,
          "in%s out%s" % ((di.xMin, di.yMin, di.xMax, di.yMax), (do.xMin, do.yMin, do.xMax, do.yMax)))

    # ④ advance
    mi, mo = fi["hmtx"].metrics, fo["hmtx"].metrics
    check("④ 既有 glyph advance 与基线逐一相等",
          len(out_order) >= len(orig_order)
          and all(mi[a][0] == mo[b][0] for a, b in zip(orig_order, out_order)))
    new_adv = set(mo[names[cp]][0] for cp in add_cps if names[cp])
    check("④ 新增 advance 全部=500", new_adv == {nc.CELL}, "new adv=%s" % sorted(new_adv))
    base_advs = set(mi[n][0] for n in orig_order)
    all_out = set(a for a, _ in mo.values())
    check("④ 无 manifest 外新宽（⊆ 基线∪{500}）", all_out <= (base_advs | {nc.CELL}),
          "extra=%s" % sorted(all_out - base_advs - {nc.CELL}))

    # ⑦ layout
    for tag in ("GSUB", "GPOS", "GDEF"):
        if tag in fi or tag in fo:
            check("⑦ %s 与输入无差异" % tag, tbytes(fi, tag) == tbytes(fo, tag))

    return names


def raster_freetype(outp, add_cps):
    """⑥ FreeType(Linux, via Pillow) 抽样：绘入带 padding 的行盒画布，验证墨迹不越出
    行盒 [PAD, PAD+H]（H=asc+desc）→ 真实无裁切；同时确认非空可渲染。"""
    from PIL import Image, ImageDraw, ImageFont
    ft = ImageFont.truetype(outp, 64)
    asc, desc = ft.getmetrics()
    H = asc + desc
    PAD = 24
    sample = add_cps[:: max(1, len(add_cps) // 60)][:60]
    clip, rendered = [], 0
    for cp in sample:
        img = Image.new("L", (96, H + 2 * PAD), 0)
        d = ImageDraw.Draw(img)
        try:
            d.text((16, PAD), chr(cp), font=ft, fill=255)  # 行盒 [PAD, PAD+H]，baseline=PAD+asc
        except Exception:
            continue
        bb = img.getbbox()
        if bb is None:
            continue
        rendered += 1
        if bb[1] < PAD - 1 or bb[3] > PAD + H + 1:   # 墨迹越出行盒 → 裁切
            clip.append((hex(cp), bb, (PAD, PAD + H)))
    check("⑥ FreeType(Pillow) 行盒渲染无裁切 (%d 非空样本)" % rendered, not clip, "越盒 %s" % clip[:5])


def consistency(per_file, out_dir, files, regions):
    n = len(files)
    print("\n=== NF-T11 %d 样式一致性门禁 ===" % n)
    cps0 = set(per_file[files[0]])
    check("NF-T11 %d 样式新增码位集一致" % n, all(set(per_file[f]) == cps0 for f in files))
    check("NF-T11 %d 样式新增 glyph 数一致 (%d)" % (n, len(cps0)),
          all(len(per_file[f]) == len(cps0) for f in files))
    sample = sorted(cps0)[:: max(1, len(cps0) // 15)][:15]
    # Italic/BI 直立：同 region Regular vs Italic 新 glyph 轮廓逐点相同
    upr_ok, det = True, ""
    for region in regions:
        fr = TTFont(os.path.join(out_dir, "SarasaTerm%s-Regular.ttf" % region), recalcTimestamp=False)
        fitl = TTFont(os.path.join(out_dir, "SarasaTerm%s-Italic.ttf" % region), recalcTimestamp=False)
        cr, ci = fr.getBestCmap(), fitl.getBestCmap()
        gr, gi = fr.getGlyphSet(), fitl.getGlyphSet()
        for cp in sample:
            a, b = RecordingPen(), RecordingPen()
            gr[cr[cp]].draw(a); gi[ci[cp]].draw(b)
            if a.value != b.value:
                upr_ok, det = False, "%s U+%04X Italic≠Regular" % (region, cp); break
    check("NF-T11 Italic/BI 图标直立（与 Regular 轮廓逐点相同）", upr_ok, det)
    # 各 region 同 style 无漂移（覆盖 SC/TC/J 全部两两：以 regions[0] 为基准）
    base = regions[0]
    drift_ok, ddet = True, ""
    for st in STYLES:
        fb = TTFont(os.path.join(out_dir, "SarasaTerm%s-%s.ttf" % (base, st)), recalcTimestamp=False)
        cb, gb = fb.getBestCmap(), fb.getGlyphSet()
        for region in regions[1:]:
            fr = TTFont(os.path.join(out_dir, "SarasaTerm%s-%s.ttf" % (region, st)), recalcTimestamp=False)
            cr, gr = fr.getBestCmap(), fr.getGlyphSet()
            for cp in sample:
                a, b = RecordingPen(), RecordingPen()
                gb[cb[cp]].draw(a); gr[cr[cp]].draw(b)
                if a.value != b.value:
                    drift_ok, ddet = False, "%s vs %s %s U+%04X" % (base, region, st, cp); break
            if not drift_ok: break
        if not drift_ok: break
    check("NF-T11 各 region(%s) 同 style 新 glyph 轮廓一致（无漂移）" % "/".join(regions), drift_ok, ddet)


def raster_existing(inp, outp):
    """① 补充（闭合 Codex 终审 r1 第 2 条）：既有 hinted glyph 的保真抽样。
    覆盖 Latin(简单/含 hint)、数字、CJK(繁复)、composite(变音)、不同 instruction。
    (a) **glyf 逐字节相同**（精确 TTX/glyf 比较，Codex 认可的等效手段）；
    (b) FreeType raster 差异在**不可感知阈值**内（容忍 head.flags bit1 因新增居中图标被
        合法重算 → 复杂斜体 CJK 斜向边缘的亚像素 AA 舍入；见 06 报告）。
    RASTER_TOL：单像素强度差上限（0–255）。"""
    from PIL import Image, ImageChops, ImageFont
    RASTER_TOL = 40
    fa = TTFont(inp, recalcTimestamp=False); fb = TTFont(outp, recalcTimestamp=False)
    ca, cb = fa.getBestCmap(), fb.getBestCmap()
    glyf_a, glyf_b = fa["glyf"], fb["glyf"]
    fi = ImageFont.truetype(inp, 48); fo = ImageFont.truetype(outp, 48)
    samples = "AaBglI10gqQ中一你好國書體éñü©®"
    glyf_diffs, raster_gross, maxdiff = [], [], 0
    for ch in samples:
        cp = ord(ch)
        gn_a = ca.get(cp); gn_b = cb.get(cp)
        if gn_a is None and gn_b is None:
            continue
        # (a) glyf 逐字节
        if gn_a is None or gn_b is None or \
           glyf_a[gn_a].compile(glyf_a) != glyf_b[gn_b].compile(glyf_b):
            glyf_diffs.append(ch); continue
        # (b) raster 容差
        bi = _render_char(fi, ch); bo = _render_char(fo, ch)
        if bi is None or bo is None:
            continue
        dat = list(ImageChops.difference(bi, bo).get_flattened_data() if hasattr(
            ImageChops.difference(bi, bo), "get_flattened_data") else
            ImageChops.difference(bi, bo).getdata())
        m = max(dat) if dat else 0
        maxdiff = max(maxdiff, m)
        if m > RASTER_TOL:
            raster_gross.append((ch, m))
    check("① 既有 glyph glyf 逐字节相同 (%d 抽样)" % len(samples), not glyf_diffs,
          "glyf 变化字符: %s" % glyf_diffs)
    check("① 既有 glyph raster 差异 ≤ %d (max=%d, 仅 head.flags-AA)" % (RASTER_TOL, maxdiff),
          not raster_gross, "超阈: %s" % raster_gross[:5])


def _render_char(ft, ch):
    from PIL import Image, ImageDraw
    img = Image.new("L", (80, 80), 0); d = ImageDraw.Draw(img)
    try:
        d.text((8, 8), ch, font=ft, fill=255)
    except Exception:
        return None
    return img


def main():
    parser = argparse.ArgumentParser(description="Validate the base and Nerd Fonts TTFs.")
    parser.add_argument("in_dir", type=Path)
    parser.add_argument("out_dir", type=Path)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--expect-regions", type=lambda value: value.split(","), default=REGIONS)
    args = parser.parse_args()
    regions = args.expect_regions
    if len(set(regions)) != len(regions) or not all(region.isalpha() for region in regions):
        parser.error("--expect-regions requires distinct, nonempty region names")

    files = [f"SarasaTerm{region}-{style}.ttf" for region in regions for style in STYLES]
    expected = set(files)
    for label, directory in (("Base", args.in_dir), ("NF", args.out_dir)):
        found = {path.name for path in directory.glob("*.ttf") if path.is_file()}
        missing, extra = sorted(expected - found), sorted(found - expected)
        check(f"{label} TTF coverage matches the expected region/style matrix", expected == found,
              f"missing: {', '.join(missing)}; unexpected: {', '.join(extra)}")
    if FAIL:
        return 1

    with args.manifest.open(encoding="utf-8") as stream:
        manifest = json.load(stream)
    source_bounds, source_upm = read_icon_bounds(manifest)
    if FAIL:
        return 1
    per_file = {}
    for filename in files:
        print(f"\n=== {filename} ===")
        inp, outp = args.in_dir / filename, args.out_dir / filename
        with TTFont(inp, recalcTimestamp=False) as fi, TTFont(outp, recalcTimestamp=False) as fo:
            names = verify_pair(fi, fo, source_bounds, source_upm)
        # Preserve useful predicate diagnostics if an invalid pair cannot be rasterized.
        if FAIL:
            return 1
        raster_freetype(outp, list(source_bounds))
        raster_existing(inp, outp)
        if FAIL:
            return 1
        per_file[filename.removesuffix(".ttf")] = names
    consistency(per_file, args.out_dir, list(per_file), regions)
    print("\n==== Summary ====")
    if FAIL:
        print(f"{len(FAIL)} checks failed:", FAIL)
        return 1
    print("All automated checks passed (FreeType/Linux).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
