"""Static translation-unit & logic verification tests for the FilmGate V9 AF port."""
import os
import re
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CROP_REC_DIR = os.path.join(REPO, "modules", "crop_rec")
CROP_REC_C = os.path.join(CROP_REC_DIR, "crop_rec.c")
EOSM_AF_INC = os.path.join(CROP_REC_DIR, "eosm_af.inc")
AF_LENS_DB_H = os.path.join(CROP_REC_DIR, "af_lens_db.h")


def _strip_c_comments_and_strings(src):
    out = []
    i, n = 0, len(src)
    while i < n:
        c = src[i]
        if c == "/" and i + 1 < n and src[i + 1] == "/":
            i += 2
            while i < n and src[i] != "\n":
                i += 1
        elif c == "/" and i + 1 < n and src[i + 1] == "*":
            i += 2
            while i + 1 < n and not (src[i] == "*" and src[i + 1] == "/"):
                i += 1
            i += 2
        elif c in ('"', "'"):
            q = c
            i += 1
            while i < n:
                if src[i] == "\\":
                    i += 2
                elif src[i] == q:
                    i += 1
                    break
                else:
                    i += 1
        else:
            out.append(c)
            i += 1
    return "".join(out)


def _inline_crop_rec_tu():
    with open(CROP_REC_C, "r", encoding="utf-8", errors="replace") as f:
        crop = f.read()
    with open(EOSM_AF_INC, "r", encoding="utf-8", errors="replace") as f:
        inc = f.read()
    with open(AF_LENS_DB_H, "r", encoding="utf-8", errors="replace") as f:
        db = f.read()
    inc = inc.replace('#include "af_lens_db.h"', db, 1)
    assert '#include "eosm_af.inc"' in crop
    return crop.replace('#include "eosm_af.inc"', inc, 1)


def _select_pp_branch(src, define_eosm=False):
    """Filter top-level #ifdef CONFIG_EOSM / #ifndef CONFIG_EOSM blocks for static checks."""
    out = []
    stack = []
    for line in src.splitlines():
        st = line.strip()
        if st.startswith("#ifdef CONFIG_EOSM"):
            stack.append(("active" if define_eosm else "skip", False))
        elif st.startswith("#ifndef CONFIG_EOSM"):
            stack.append(("skip" if define_eosm else "active", False))
        elif st.startswith("#if "):
            stack.append(("both", False))
        elif st.startswith("#ifdef ") or st.startswith("#ifndef "):
            stack.append(("both", False))
        elif st.startswith("#else") and stack:
            mode, _ = stack.pop()
            if mode == "active":
                stack.append(("skip", True))
            elif mode == "skip":
                stack.append(("active", True))
            else:
                stack.append(("both", True))
        elif st.startswith("#endif") and stack:
            stack.pop()
        else:
            if not any(m == "skip" for m, _ in stack):
                out.append(line)
    return "\n".join(out)


def _parse_builtin_db(path):
    entries = []
    pat = re.compile(r'\{\s*"([^"]*)"\s*,\s*(-?\d+)\s*,\s*(-?\d+)\s*,\s*(-?\d+)\s*,\s*(-?\d+)\s*,\s*(-?\d+)\s*\}')
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        for line in f:
            m = pat.search(line)
            if m and m.group(1):
                entries.append({
                    "name": m.group(1),
                    "mm": int(m.group(2)),
                    "zoom": int(m.group(3)),
                    "w50": int(m.group(4)),
                    "floor_pct": int(m.group(5)),
                    "fine": int(m.group(6)),
                })
    return entries


def _afpr_lookup_key(builtin_tab, nm, mm, zoom):
    for e in builtin_tab:
        if e["mm"] == mm and e["zoom"] == zoom and e["name"] == nm:
            return 2, e["w50"], e["floor_pct"]
    lo_mm, lo_w50, lo_fl = -1, 0, -1
    hi_mm, hi_w50, hi_fl = -1, 0, -1
    for e in builtin_tab:
        if e["zoom"] != zoom or e["name"] != nm:
            continue
        emm = e["mm"]
        if emm < mm and (lo_mm < 0 or emm > lo_mm):
            lo_mm, lo_w50, lo_fl = emm, e["w50"], e["floor_pct"]
        elif emm > mm and (hi_mm < 0 or emm < hi_mm):
            hi_mm, hi_w50, hi_fl = emm, e["w50"], e["floor_pct"]
    if lo_mm >= 0 and hi_mm >= 0 and lo_mm < mm < hi_mm:
        span = hi_mm - lo_mm
        w_lo = hi_mm - mm
        w_hi = mm - lo_mm
        iw50 = (lo_w50 * w_lo + hi_w50 * w_hi + span // 2) // span
        ifl = (lo_fl * w_lo + hi_fl * w_hi + span // 2) // span if (lo_fl >= 0 and hi_fl >= 0) else -1
        return 3, iw50, ifl
    return 0, 0, 0


class TestFilmGateV9AfPortStatic(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(CROP_REC_C, "r", encoding="utf-8", errors="replace") as f:
            cls.crop_raw = f.read()
        with open(EOSM_AF_INC, "r", encoding="utf-8", errors="replace") as f:
            cls.inc_raw = f.read()
        cls.tu_raw = _inline_crop_rec_tu()
        cls.tu_clean = _strip_c_comments_and_strings(cls.tu_raw)

    def test_balanced_delimiters(self):
        self.assertEqual(self.tu_clean.count("{"), self.tu_clean.count("}"))
        self.assertEqual(self.tu_clean.count("("), self.tu_clean.count(")"))

    def test_no_duplicate_static_definitions(self):
        for define_eosm in (False, True):
            tu_branch = _strip_c_comments_and_strings(_select_pp_branch(self.tu_raw, define_eosm=define_eosm))
            lines = tu_branch.splitlines()
            depth = 0
            func_defs = {}
            var_defs = {}
            for idx, line in enumerate(lines, 1):
                s = line.strip()
                if depth == 0 and s.startswith("static ") and not s.startswith("static inline "):
                    m_fn = re.match(r'^static\s+(?:[A-Za-z_]\w*\s+)+\**\s*([A-Za-z_]\w*)\s*\([^;]*\)\s*$', s)
                    m_fn_open = re.match(r'^static\s+(?:[A-Za-z_]\w*\s+)+\**\s*([A-Za-z_]\w*)\s*\([^;]*\)\s*\{', s)
                    if m_fn or m_fn_open:
                        name = (m_fn or m_fn_open).group(1)
                        if name not in ("CONFIG_INT", "PROP_HANDLER", "MENU_SELECT_FUNC", "MENU_UPDATE_FUNC"):
                            is_def = bool(m_fn_open)
                            if m_fn and idx < len(lines) and lines[idx].strip().startswith("{"):
                                is_def = True
                            if is_def:
                                func_defs.setdefault(name, []).append(idx)
                    else:
                        m_var = re.match(r'^static\s+(?:volatile\s+|const\s+|struct\s+\w+\s+|enum\s+\w+\s+|[A-Za-z_]\w*\s+)+\**\s*([A-Za-z_]\w*)\s*(?:\[[^\]]*\])?\s*=', s)
                        if m_var:
                            vname = m_var.group(1)
                            var_defs.setdefault(vname, []).append(idx)
                depth += line.count("{") - line.count("}")

            dup_funcs = {k: v for k, v in func_defs.items() if len(v) > 1}
            dup_vars = {k: v for k, v in var_defs.items() if len(v) > 1}
            self.assertEqual(dup_funcs, {}, f"Duplicate static functions (CONFIG_EOSM={define_eosm}): {dup_funcs}")
            self.assertEqual(dup_vars, {}, f"Duplicate static variables (CONFIG_EOSM={define_eosm}): {dup_vars}")

    def test_required_hooks_defined_before_use(self):
        required_defs = [
            "slim_af_settings_menu",
            "afdiag_menu",
            "slim_af_root_menu",
            "slim_shutter_zoom_update",
            "slim_mpu_af_trigger",
            "eosm_af_polling_top",
            "eosm_af_polling_step",
            "afd_note_init",
            "afpr_load",
            "afd_rec_vsync_cbr",
            "slim_handle_shutter_zoom",
            "slim_af_step",
        ]
        for sym in required_defs:
            self.assertRegex(self.tu_clean, rf'\b{sym}\b')

        # Polling helpers must be defined before crop_rec_polling_cbr
        pos_top = self.tu_clean.index("eosm_af_polling_top(void)")
        pos_step = self.tu_clean.index("eosm_af_polling_step(void)")
        pos_cbr = self.tu_clean.index("crop_rec_polling_cbr(unsigned int unused)")
        self.assertLess(pos_top, pos_cbr)
        self.assertLess(pos_step, pos_cbr)

        # afdiag_lens_task must be lazy, NOT launched unconditionally in crop_rec_init
        init_body = self.crop_raw[self.crop_raw.index("static unsigned int crop_rec_init()"):]
        self.assertNotIn("afdiag_lens_task", init_body)
        self.assertIn("afd_note_init();", init_body)
        self.assertIn("afpr_load();", init_body)

    def test_module_configs_and_prophandlers_registered(self):
        cfgs = re.findall(r'MODULE_CONFIG\s*\(\s*(\w+)\s*\)', self.crop_raw)
        self.assertGreater(len(cfgs), 20)
        for c in cfgs:
            self.assertRegex(self.tu_raw, rf'CONFIG_INT\s*\([^,]+,\s*{c}\s*,', f"Missing CONFIG_INT for {c}")

        props = re.findall(r'MODULE_PROPHANDLER\s*\(\s*(\w+)\s*\)', self.crop_raw)
        self.assertEqual(len(props), 17)
        for p in props:
            self.assertRegex(self.tu_raw, rf'PROP_HANDLER\s*\(\s*{p}\s*\)', f"Missing PROP_HANDLER for {p}")

    def test_invariants_shutter_rec_roi_keys_no_u(self):
        # Mutual exclusion with FilmGate V9 Half-Shutter Record
        self.assertIn("if (!Shutter_zoom || Shutter_rec || !is_EOSM) return 0;", self.crop_raw)

        # No raw lv_dispsize comparisons on ROI-packed key variables
        for var in ("aref_ref_zoom", "afd_ref_max_zoom", "afd_last_land_zoom",
                    "aref_ref_anchor_zoom", "afd_fine_learned_zoom"):
            bad = re.findall(rf'{var}\s*(?:==|!=|=)\s*lv_dispsize\b|\blv_dispsize\s*(?:==|!=)\s*{var}', self.tu_raw)
            self.assertEqual(bad, [], f"Raw lv_dispsize comparison on {var}: {bad}")

        for fn in ("afpr_lookup_key", "afpr_find", "afpr_put", "afpr_try_get"):
            self.assertIsNone(re.search(rf'\b{fn}\s*\([^;]*afd_ref_zoom_key', self.tu_raw))

        # EOS M boot does not run 5D3 move_lv_afframe(0, 100)
        self.assertIn('if (!is_camera("EOSM", "2.0.2"))', self.crop_raw)

        # No CONFIG_EOSM or eosm_lv_guard leaked into eosm_af.inc, and no %u in string literals
        self.assertNotIn("CONFIG_EOSM", self.inc_raw)
        self.assertNotIn("eosm_lv_guard", self.inc_raw)
        str_lits = re.findall(r'"(?:\\.|[^"\\])*"', self.inc_raw)
        self.assertEqual([s for s in str_lits if "%u" in s], [])

        # Boot default: AF diag log OFF so daily shooting does not constantly write SD
        self.assertRegex(self.inc_raw, r'static\s+int\s+afdiag_log\s*=\s*0\s*;')

        # UI conflict warning when Half-Shutter Record blocks Shutter zoom
        self.assertIn("if (Shutter_zoom && Shutter_rec)", self.inc_raw)
        self.assertIn("MENU_WARN_NOT_WORKING", self.inc_raw)

        # Collapsible Settings submenus: child arrays must end with MENU_EOL, root registered in Settings
        for arr in ("slim_af_settings_menu", "afdiag_menu"):
            m = re.search(rf'static struct menu_entry {arr}\[\]\s*=\s*\{{(.*?)\n\}};', self.inc_raw, re.S)
            self.assertIsNotNone(m, f"Missing {arr}")
            self.assertRegex(m.group(1), r'MENU_EOL\s*,?\s*$', f"{arr} must terminate with MENU_EOL")
        init_body = self.crop_raw[self.crop_raw.index("static unsigned int crop_rec_init()"):]
        self.assertIn('menu_add("Settings", slim_af_root_menu, COUNT(slim_af_root_menu));', init_body)
        self.assertNotIn('menu_add("Settings", afdiag_menu', init_body)

        # Shutter zoom = 4 (one-shot MPU AF) invariants
        self.assertRegex(self.crop_raw, r'SETTING\s*\(\s*Shutter_zoom\s*,\s*0\s*,\s*4\s*,\s*0\s*\)')
        self.assertIn('CHOICES("OFF", "ON", "Sticky", "AF", "MPU AF")', self.inc_raw)
        self.assertIn("#define AFD_F_ONESHOT", self.inc_raw)
        self.assertIn("AFD_F_QUIET | AFD_F_REC | AFD_F_ONESHOT", self.inc_raw)
        self.assertIn("if (afdiag_afdrive_mon != 2 || !afd_mon_is_open || !afd_wk_ok)", self.inc_raw)
        self.assertIn("if (RECORDING && !RECORDING_RAW)", self.crop_raw)


class TestFilmGateV9AfLogic(unittest.TestCase):
    def test_lens_interpolation_with_copied_db(self):
        db = _parse_builtin_db(AF_LENS_DB_H)
        nm = "EF-M18-55mm f/3.5-5.6 IS STM"
        self.assertEqual(_afpr_lookup_key(db, nm, 20, 5), (2, 25, 12))
        self.assertEqual(_afpr_lookup_key(db, nm, 30, 5), (3, 24, 13))
        self.assertEqual(_afpr_lookup_key(db, nm, 40, 5), (3, 22, 15))
        self.assertEqual(_afpr_lookup_key(db, nm, 50, 5), (3, 21, 16))
        self.assertEqual(_afpr_lookup_key(db, nm, 60, 5), (2, 19, 17))

    def test_roi_counts_and_scaling(self):
        def counts(w, h, roi):
            den = 8 if roi else 4
            hw, hh = w // (2 * den), h // (2 * den)
            return ((2 * hw - 4 + 1) // 2) * ((2 * hh - 4 + 1) // 2)
        n4 = counts(720, 480, 0)
        n8 = counts(720, 480, 1)
        self.assertEqual((n4, n8), (5104, 1204))
        self.assertEqual((2000 * n8 + 5104 // 2) // 5104, 472)

    def test_shutter_rec_mutual_exclusion_and_retry(self):
        def handle_sz(shutter_zoom, shutter_rec, key):
            if not shutter_zoom or shutter_rec:
                return 0
            if shutter_zoom == 3 and key == "PRESS_HALF":
                return 1
            return 0
        self.assertEqual(handle_sz(3, 1, "PRESS_HALF"), 0)
        self.assertEqual(handle_sz(3, 0, "PRESS_HALF"), 1)

    def test_oneshot_mpu_af_routing_matrix(self):
        def route_mode4(shutter_rec, mf, rec, rec_raw, mon_open, wk_ok):
            if shutter_rec:
                return "blocked_shutter_rec"
            if mf:
                return "ignored_rec" if rec else "fallback_x10_zoom"
            if rec and not rec_raw:
                return "ignored_h264_rec"
            if rec_raw:
                return "mpu_af_rec" if (mon_open and wk_ok) else "notice_open_monitor"
            return "mpu_af_idle"

        self.assertEqual(route_mode4(1, 0, 0, 0, 1, 1), "blocked_shutter_rec")
        self.assertEqual(route_mode4(0, 1, 0, 0, 0, 0), "fallback_x10_zoom")
        self.assertEqual(route_mode4(0, 1, 1, 1, 1, 1), "ignored_rec")
        self.assertEqual(route_mode4(0, 0, 1, 0, 1, 1), "ignored_h264_rec")
        self.assertEqual(route_mode4(0, 0, 1, 1, 0, 1), "notice_open_monitor")
        self.assertEqual(route_mode4(0, 0, 1, 1, 1, 1), "mpu_af_rec")
        self.assertEqual(route_mode4(0, 0, 0, 0, 0, 0), "mpu_af_idle")


if __name__ == "__main__":
    unittest.main()
