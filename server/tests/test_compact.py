# -*- coding: utf-8 -*-
"""compact 抑制的回归测试：PreCompact 写标记，窗口内的 Stop 不弹窗。"""

import os
import time

from claude_notify import compact


def marker(home, session_id):
    return home / ("compact-%s.marker" % session_id)


def test_consume_returns_true_exactly_once_after_mark(home):
    compact.mark_compact("s1")
    assert compact.consume_compact_stop("s1") is True
    assert compact.consume_compact_stop("s1") is False
    assert not marker(home, "s1").exists()


def test_consume_is_false_without_marker(home):
    assert compact.consume_compact_stop("s1") is False


def test_expired_marker_is_consumed_but_not_treated_as_fresh(home):
    compact.mark_compact("s1")
    old = time.time() - compact.COMPACT_SUPPRESS_WINDOW - 5
    os.utime(str(marker(home, "s1")), (old, old))
    assert compact.consume_compact_stop("s1") is False
    assert not marker(home, "s1").exists()


def test_markers_are_per_session_and_empty_session_is_global(home):
    compact.mark_compact("")
    assert (home / "compact-_global.marker").exists()
    assert compact.consume_compact_stop("other") is False
    assert compact.consume_compact_stop("") is True


def test_stale_markers_are_swept_on_next_consume(home):
    compact.mark_compact("old")
    stale = time.time() - 3700
    os.utime(str(marker(home, "old")), (stale, stale))
    compact.consume_compact_stop("s2")
    assert not marker(home, "old").exists()


def test_session_id_cannot_escape_the_directory(home):
    compact.mark_compact("../../etc/evil")
    names = os.listdir(str(home))
    assert names == ["compact-.._.._etc_evil.marker"]
