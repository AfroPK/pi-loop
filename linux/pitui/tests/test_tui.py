"""Headless tests for pi-loop-tui: layout widths, feed parsing, stage tracking and key handling.
Run from linux/:  python -m unittest discover -s pitui/tests"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from pitui import keys, model, view          # noqa: E402
from pitui.text import clip, width, wrap      # noqa: E402

FEED = [
    "══ slice 1: plan  (total 0m00s)",
    "0:01 [plan] 💭 thinking about the board layout",
    "0:01 [plan] 💭 more thinking in the same block",
    "0:02 [plan] read SPEC.md",
    "0:02 [plan] ✅ 120 lines",
    "0:03 [plan] │ Writing PLAN.md: 漢字テスト 👍🏽 مرحبا " + "long words " * 20,
    "0:04 [plan] ⚡ 38.2 tok/s · 512 tok",
    "══ slice 1: review plan  (total 0m05s)",
    "0:06 [review] bash npm test",
    "0:07 [review] ❌ exit 1: 2 failing",
    "══ slice 1: exec  (total 0m09s)",
]


def make_run(lines=FEED, t=100.0):
    run = model.Run(t0=0.0)
    for i, l in enumerate(lines):
        model.on_line(run, l, t + i)
    return run


def frame(run, ui=None, h=30, w=100, plan=None):
    return view.render(run, plan or model.PlanInfo(), {"gpu": ("qwen4", True), "vram": ""}, ui or view.UI(), h, w, 200.0)


class Text(unittest.TestCase):
    def test_widths(self):
        self.assertEqual(width("abc"), 3)
        self.assertEqual(width("漢字"), 4)
        self.assertEqual(width("👍🏽"), 2)
        self.assertEqual(width("é"), 1)           # combining accent
        self.assertEqual(width("❤️"), 2)                 # VS16 makes it an emoji

    def test_clip_never_splits_wide_chars(self):
        self.assertEqual(clip("漢字テスト", 5), "漢字…")
        self.assertLessEqual(width(clip("👍🏽👍🏽👍🏽", 4)), 4)

    def test_wrap_fits(self):
        for w in (10, 23, 40):
            for line in wrap("漢字テスト and emoji 👍🏽 and مرحبا " * 4, w, 2):
                self.assertLessEqual(width(line), w)


class Layout(unittest.TestCase):
    def test_every_row_fits(self):
        run = make_run()
        for h, w in ((30, 100), (20, 70), (16, 60), (50, 200)):
            for side in (None, True, False):
                cv = frame(run, view.UI(side=side), h, w)
                self.assertEqual(len(cv.lines()), h)
                for line in cv.lines():
                    self.assertLessEqual(width(line), w, (h, w, line))

    def test_too_small(self):
        text = "\n".join(frame(make_run(), h=10, w=40).lines())
        self.assertIn("needs at least", text)

    def test_side_panel_auto(self):
        self.assertIn("PLAN", "\n".join(frame(make_run(), w=120).lines()))
        self.assertNotIn("REVIEWS", "\n".join(frame(make_run(), w=80).lines()))

    def test_empty_state(self):
        text = "\n".join(frame(model.Run(t0=0.0)).lines())
        self.assertIn("Waiting for the first agent output", text)

    def test_help_overlay(self):
        text = "\n".join(frame(make_run(), view.UI(help=True)).lines())
        self.assertIn("thinking: full", text)

    def test_state_has_symbol_not_only_colour(self):
        top = frame(make_run()).lines()[0]
        self.assertIn("● running", top)
        self.assertIn("✓ plan", top)


class Model(unittest.TestCase):
    def test_stages(self):
        run = make_run()
        self.assertEqual(run.slice, "1")
        self.assertEqual(run.stage, "exec")
        self.assertEqual([s.name for s in run.stages], ["plan", "review plan", "exec"])
        self.assertEqual(run.last_tps, "38.2")
        self.assertEqual(dict(model.step_states(run)),
                         {"plan": "done", "review": "done", "exec": "active", "code review": "todo"})

    def test_hidden_lines(self):
        run = make_run(["\x1emodel x qwen4", "\x1elive exec gen 30.5 120"])
        self.assertEqual(run.agent_model, "qwen4")
        self.assertEqual(run.lines, [])
        self.assertEqual(model.speed(run, 1000.0)[1], "idle")

    def test_status(self):
        run = make_run(FEED + ["══ DONE: all slices finished  (total 1m00s)"])
        self.assertEqual(run.status, "done")
        run = make_run()
        model.on_exit(run, 1, 300.0)
        self.assertEqual(run.status, "failed")

    def test_classify(self):
        self.assertEqual(view.classify(FEED[1])[2], "think")
        self.assertEqual(view.classify(FEED[4])[2], "ok")
        self.assertEqual(view.classify(FEED[9])[2], "fail")
        self.assertEqual(view.classify(FEED[0])[2], "header")
        self.assertEqual(view.classify("plain pi-loop note")[2], "loop")

    def test_think_modes(self):
        run = make_run()
        n = {m: sum(1 for r in view.feed_rows(run, view.UI(think=m), 80) if any(role == "think" for _, role in r[0]))
             for m in range(3)}
        self.assertEqual((n[0], n[1], n[2]), (2, 1, 0))

    def test_usage_and_active_tool_and_provider_strip(self):
        run = make_run([
            "══ slice 1: exec  (total 0m00s)",
            "\x1emodel exec qwen36iq3/qwen4-35b-iq3xxs-local",
            "\x1eusage exec 24100 22654 512",
            "\x1elive exec tool:bash 0.0 0",
        ], t=100.0)
        self.assertEqual(model.model_name(run, "qwen4-35b-iq3xxs-local"), "qwen4-35b-iq3xxs-local")
        self.assertEqual(run.ctx_tokens, 24100)
        self.assertEqual(run.kv_pct, 94)
        self.assertEqual(model.speed(run, 105.0), ("running bash…", "busy"))
        top_stats = frame(run, h=30, w=120).lines()[1]
        self.assertIn("24.1K/128K", top_stats)
        self.assertIn("KV 94%", top_stats)
        # New stage resets per-session context stats
        model.on_line(run, "══ slice 1: code review  (total 1m00s)", 160.0)
        self.assertEqual(run.ctx_tokens, 0)
        self.assertEqual(run.kv_pct, -1)

    def test_side_panel_keeps_all_sections_visible_with_many_boxes(self):
        plan = model.PlanInfo(
            title="Big Slice with 12 boxes",
            boxes=[(i < 6, f"Step item number {i+1}") for i in range(12)],
            plan_review="clean",
            code_review="VERDICT: PASS",
            queued=["Slice 2: Next feature", "Slice 3: Polish"],
            finished=1,
            exists=True,
        )
        txt = "\n".join(frame(make_run(), h=30, w=120, plan=plan).lines())
        for sec in ("PLAN", "REVIEWS", "QUEUE", "STAGES"):
            self.assertIn(sec, txt)
        self.assertIn("done", txt)

    def test_code_review_short_tag_and_new_glyphs(self):
        run = make_run([
            "══ slice 1: code review  (total 1m00s)",
            "0:01 [code-review] ◉ look  index.html check layout",
            "0:02 [code-review]   ✓ 2.1s  ok",
        ])
        txt = "\n".join(frame(run, h=24, w=100).lines())
        self.assertIn("c-rev", txt)
        self.assertNotIn("code-r…", txt)


class PlanFiles(unittest.TestCase):
    def test_reads_state_from_pi_loop_dir(self):
        with tempfile.TemporaryDirectory() as d:
            st = os.path.join(d, ".pi-loop")
            os.makedirs(st)
            with open(os.path.join(st, "PLAN.md"), "w", encoding="utf-8") as f:
                f.write("# Plan: Add widget\n- [x] 1. done\n- [ ] 2. open\nReviewed: no corrections\n"
                        "## Blockers\n(none)\n## Follow-up\nsee .pi-loop/PLAN.next.md\n")
            with open(os.path.join(st, "PLAN.review.md"), "w", encoding="utf-8") as f:
                f.write("VERDICT: PASS\n")
            with open(os.path.join(st, "PLAN.next.md"), "w", encoding="utf-8") as f:
                f.write("## Slice 2: Next thing\n")
            for n in (1, 2):
                open(os.path.join(st, f"PLAN.done-{n}.md"), "w", encoding="utf-8").close()
            p = model.read_plan(d)
            self.assertTrue(p.exists)
            self.assertEqual(p.title, "Add widget")
            self.assertEqual(p.boxes, [(True, "1. done"), (False, "2. open")])
            self.assertEqual(p.plan_review, "clean")
            self.assertEqual(p.blocker, "")
            self.assertEqual(p.code_review, "VERDICT: PASS")
            self.assertEqual(p.queued, ["2: Next thing"])
            self.assertEqual(p.finished, 2)

    def test_legacy_root_plan_still_readable(self):
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "PLAN.md"), "w", encoding="utf-8") as f:
                f.write("# Plan: Legacy\n- [ ] 1. step\n")
            p = model.read_plan(d)
            self.assertTrue(p.exists)
            self.assertEqual(p.title, "Legacy")


class Keys(unittest.TestCase):
    def setUp(self):
        self.run = make_run(FEED + [f"0:{10 + i:02d} [exec] step {i}" for i in range(60)])
        self.ui = view.UI()
        frame(self.run, self.ui)

    def press(self, k, status="running"):
        r = keys.handle(self.ui, k if isinstance(k, int) else ord(k), status)
        frame(self.run, self.ui)
        return r

    def test_scroll_pauses_and_end_resumes(self):
        self.press(keys.curses.KEY_UP)
        self.assertFalse(self.ui.follow)
        self.assertIn("paused", frame(self.run, self.ui).lines()[-1])
        self.press(keys.curses.KEY_END)
        self.assertTrue(self.ui.follow)

    def test_paused_view_holds_still(self):
        self.press(keys.curses.KEY_UP)
        before = frame(self.run, self.ui).lines()[3:10]
        for i in range(5):
            model.on_line(self.run, f"1:{i:02d} [exec] new line {i}", 500.0)
        after = frame(self.run, self.ui).lines()[3:10]
        self.assertEqual(before, after)
        self.assertEqual(self.ui.unseen, 5)

    def test_quit_asks_while_running(self):
        self.assertIsNone(self.press("q"))
        self.assertTrue(self.ui.quitting)
        self.assertIsNone(self.press("x"))              # any other key keeps running
        self.press("q")
        self.assertEqual(self.press("y"), "quit")
        self.assertEqual(keys.handle(view.UI(), ord("q"), "done"), "quit")

    def test_help_toggles(self):
        self.press("?")
        self.assertTrue(self.ui.help)
        self.press("j")
        self.assertFalse(self.ui.help)

    def test_search(self):
        self.press("/")
        for ch in "step 1":
            self.press(ch)
        self.press(10)
        self.assertEqual(self.ui.query, "step 1")
        self.assertGreater(len(self.ui.matches), 1)
        self.assertEqual(self.ui.match, len(self.ui.matches) - 1)   # jumped to the newest match
        self.press("n")
        self.assertEqual(self.ui.match, len(self.ui.matches) - 2)
        self.press(27)
        self.assertEqual(self.ui.query, "")

    def test_thinking_and_panel(self):
        self.press("t")
        self.assertEqual(view.THINK[self.ui.think], "off")
        self.press("s")
        self.assertIs(self.ui.side, False)              # 100 wide shows the panel, so s hides it

    def test_mouse_wheel_and_arrows_together(self):
        # Scroll up with mouse wheel, fine-tune with arrow keys, scroll back with wheel + down arrow
        keys.handle(self.ui, keys.curses.KEY_MOUSE, "running", (10, 5, keys.WHEEL_UP), (30, 100))
        self.assertFalse(self.ui.follow)
        self.assertEqual(self.ui.scroll, 3)
        keys.handle(self.ui, keys.curses.KEY_UP, "running")
        self.assertEqual(self.ui.scroll, 4)
        keys.handle(self.ui, keys.curses.KEY_DOWN, "running")
        self.assertEqual(self.ui.scroll, 3)
        keys.handle(self.ui, keys.curses.KEY_MOUSE, "running", (10, 5, keys.WHEEL_DOWN), (30, 100))
        self.assertTrue(self.ui.follow)
        self.assertEqual(self.ui.scroll, 0)

    def test_mouse_drag_highlight_and_copy_pane_clamped(self):
        cv = frame(self.run, self.ui)
        self.assertIsNotNone(self.ui.div_x)
        # Drag across 2 feed rows and past the divider: should clamp to the left feed pane only
        act = keys.handle(self.ui, keys.curses.KEY_MOUSE, "running", (2, 3, keys.BUTTON1_PRESSED), (cv.h, cv.w))
        self.assertIsNone(act)
        act = keys.handle(self.ui, keys.curses.KEY_MOUSE, "running", (cv.w - 2, 4, keys.REPORT_MOUSE_POSITION), (cv.h, cv.w))
        self.assertIsNone(act)
        self.assertFalse(self.ui.follow)                 # dragging pauses live follow so text stays put
        act = keys.handle(self.ui, keys.curses.KEY_MOUSE, "running", (cv.w - 2, 4, keys.BUTTON1_RELEASED), (cv.h, cv.w))
        self.assertEqual(act, "copy")
        txt = view.selected_text(cv, self.ui)
        self.assertTrue(len(txt) > 0)
        self.assertNotIn("PLAN", txt)                    # side panel not scooped into feed selection
        self.assertNotIn("│", txt.split("\n")[0][-2:])
        # Right-click and 'c' re-copy active selection; Esc clears selection without clearing search
        self.assertEqual(keys.handle(self.ui, keys.curses.KEY_MOUSE, "running", (5, 4, keys.BUTTON3_PRESSED), (cv.h, cv.w)), "copy")
        self.assertEqual(keys.handle(self.ui, ord("c"), "running"), "copy")
        keys.handle(self.ui, 27, "running")
        self.assertIsNone(view.sel_ordered(self.ui))

    def test_mouse_wheel_scrolls(self):
        keys.handle(self.ui, keys.curses.KEY_MOUSE, "running", keys.WHEEL_UP)
        self.assertFalse(self.ui.follow)
        self.assertEqual(self.ui.scroll, 3)
        keys.handle(self.ui, keys.curses.KEY_MOUSE, "running", keys.WHEEL_DOWN)
        self.assertTrue(self.ui.follow)
        self.assertEqual(self.ui.scroll, 0)


if __name__ == "__main__":
    unittest.main()
