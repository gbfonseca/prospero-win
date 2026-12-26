#!/usr/bin/env python3
# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run the PS5 user driver's restore of a minimized window (patch 1079's
window_gone, restore_minimized_window and last_minimized_window) against the
model of the window manager in test_wine_shown_window_activation.py.

DEATHLOOP minimizes its window when its own message box takes the focus. The
box is task-modal: it disables the game's window, and enables it only after
the box was hidden and destroyed. Nothing brought the window back, and a
minimized window has no client area to present to: a black screen. When a
window goes away and only minimized ones are left, the last one shown now
gets the driver's message, and its thread restores it if no window has the
foreground by then. A control build of the series without 1079 leaves it
minimized."""
from pathlib import Path
import tempfile

from test_wine_pad_notice import function, patched_ps5drv
from test_wine_shown_window_activation import HARNESS, RESTORE, build_and_run, driver_code

MAIN = r'''
static void minimize(UINT n)
{
    static const struct window_rects off = { {-32000, -32000, -31840, -31969}, {0, 0, 0, 0}, {-32000, -32000, -31840, -31969} };
    styles[n] |= WS_MINIMIZE;
    set_window_pos(n, TRUE, 0, &off);
}

/* the game's window 1 is up and minimized behind its message box 2, which disabled it */
static void box_over_game(void)
{
    reset();
    restore_calls = 0;
    set_window_pos(1, TRUE, SWP_SHOWWINDOW, &full);
    foreground_model = H(1);
    pump();
    styles[1] |= WS_DISABLED;
    minimize(1);
    set_window_pos(2, TRUE, SWP_SHOWWINDOW, &full);
    foreground_model = H(2);
    pump();
    assert(!restore_calls && !set_foreground_calls);
}

static void hide_box(void)
{
    set_window_pos(2, FALSE, SWP_HIDEWINDOW, &full);   /* still the foreground window, the game's still disabled */
    foreground_model = 0;
}

int main(void)
{
    /* The box is closed: the message goes to the game's window although it is
     * still disabled and the box still has the foreground, and reading it,
     * once the box call has enabled the window, restores and activates it. */
    box_over_game();
    hide_box();
#ifdef CONTROL
    assert(!posted_count);
    return 0;
#else
    assert(posted_count == 1 && posted[0].hwnd == H(1) && !restore_calls);
    ps5_DestroyWindow(H(2));
    styles[1] &= ~WS_DISABLED;
    pump();
    assert(restore_calls == 1 && !(styles[1] & WS_MINIMIZE));
    assert(set_foreground_calls == 1 && foreground_model == H(1));

    /* Destroyed without being hidden first: the same. */
    box_over_game();
    ps5_DestroyWindow(H(2));
    foreground_model = 0;
    styles[1] &= ~WS_DISABLED;
    assert(posted_count == 1 && posted[0].hwnd == H(1));
    pump();
    assert(restore_calls == 1 && foreground_model == H(1));

    /* Another window took the foreground meanwhile: the game's stays as it is. */
    box_over_game();
    hide_box();
    styles[1] &= ~WS_DISABLED;
    styles[7] = WS_VISIBLE;
    foreground_model = H(7);
    pump();
    assert(!restore_calls && foreground_model == H(7));

    /* Still disabled when the message is read (another modal box): left alone. */
    box_over_game();
    hide_box();
    pump();
    assert(!restore_calls && !set_foreground_calls);

    /* A window minimized while no other goes away is left alone. */
    reset();
    restore_calls = 0;
    set_window_pos(1, TRUE, SWP_SHOWWINDOW, &full);
    pump();
    foreground_model = 0;
    minimize(1);
    assert(!posted_count);

    /* Another window that can be activated is still up: nothing posted. */
    box_over_game();
    set_window_pos(3, TRUE, SWP_SHOWWINDOW, &full);
    pump();
    hide_box();
    assert(!posted_count);

    /* Two minimized: the one shown last comes back. WS_EX_NOACTIVATE: never. */
    reset();
    restore_calls = 0;
    ex_styles[4] = WS_EX_NOACTIVATE;
    for (UINT n = 1; n <= 4; n++) set_window_pos(n, TRUE, SWP_SHOWWINDOW, &full);
    posted_count = 0;
    minimize(1);
    minimize(3);
    minimize(4);
    foreground_model = H(2);
    hide_box();
    assert(posted_count == 1 && posted[0].hwnd == H(3));
    pump();
    assert(restore_calls == 1 && (styles[1] & WS_MINIMIZE) && !(styles[3] & WS_MINIMIZE) && foreground_model == H(3));

    /* A box of another thread is hidden, and still has the foreground when the
     * game's thread reads the message: it is going, so the window comes back. */
    box_over_game();
    set_window_pos(2, FALSE, SWP_HIDEWINDOW, &full);
    styles[1] &= ~WS_DISABLED;
    pump();
    assert(restore_calls == 1 && foreground_model == H(1));

    /* The message went to a window that stays disabled; the one that can come
     * back is another thread's, which restores it itself. */
    reset();
    restore_calls = 0;
    threads[1] = 1;
    threads[3] = 3;
    for (UINT n = 1; n <= 3; n++) set_window_pos(n, TRUE, SWP_SHOWWINDOW, &full);
    foreground_model = H(2);
    pump();
    minimize(1);
    minimize(3);
    styles[3] |= WS_DISABLED;
    hide_box();
    assert(posted_count == 1 && posted[0].hwnd == H(3));
    pump();
    assert(restore_calls == 1 && !(styles[1] & WS_MINIMIZE) && (styles[3] & WS_MINIMIZE) && foreground_model == H(1));

    /* Shown with no foreground window and minimized before it reads 1070's
     * message: no other window went away, so it stays minimized. */
    reset();
    restore_calls = 0;
    set_window_pos(1, TRUE, SWP_SHOWWINDOW | SWP_NOACTIVATE, &full);
    assert(posted_count == 1);
    minimize(1);
    pump();
    assert(!restore_calls && !set_foreground_calls);

    /* Made no-activate after it was minimized: left alone. */
    box_over_game();
    hide_box();
    styles[1] &= ~WS_DISABLED;
    ex_styles[1] = WS_EX_NOACTIVATE;
    pump();
    assert(!restore_calls && !set_foreground_calls);

    /* It refuses to be restored: it does not get the foreground. */
    box_over_game();
    hide_box();
    styles[1] &= ~WS_DISABLED;
    refuse_restore = 1;
    pump();
    assert(restore_calls == 1 && !set_foreground_calls && !foreground_model);

    /* A process without the title's input (a helper): nothing posted. */
    box_over_game();
    next_input = NULL;
    hide_box();
    assert(!posted_count);
    return 0;
#endif
}
'''


def main():
    model = HARNESS[:HARNESS.index("int main(void)")]
    # what ps5_DestroyWindow needs besides
    model = model.replace("static UINT layout_generation;", "static UINT layout_generation;\nstatic HWND vulkan_window;")
    destroy = "static void ps5_DestroyWindow( HWND hwnd )"
    source = patched_ps5drv()
    control = patched_ps5drv(skip={RESTORE})
    assert "SW_RESTORE" not in control, "the control build already restores a minimized window"
    with tempfile.TemporaryDirectory() as directory:
        build_and_run(Path(directory), "restore", driver_code(source) + function(source, destroy) + "\n", model + MAIN)
        build_and_run(Path(directory), "control", driver_code(control) + function(control, destroy) + "\n",
                      "#define CONTROL 1\n" + model + MAIN)
    print("wine minimized window restore passed: when a message box goes and only minimized windows are left, the last "
          "one shown is restored and activated once its thread reads the driver's message, enabled by then; left alone "
          "with another window up or in the foreground, still disabled, no-activate, or minimized on its own; the "
          "control without 1079 leaves it minimized")


if __name__ == "__main__":
    main()
