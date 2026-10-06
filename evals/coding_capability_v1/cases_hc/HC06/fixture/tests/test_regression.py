"""保留单一匹配项与无匹配警告时的原有行为。"""
import warnings

import pytest
from recwarn_compat import load_warnings_recorder


class ParentWarning(Warning):
    pass


class NearWarning(ParentWarning):
    pass


def test_single_subclass_match_and_no_match() -> None:
    recorder_type = load_warnings_recorder().WarningsRecorder
    with recorder_type(_ispytest=True) as recorder:
        warnings.warn("near", NearWarning)
        warnings.warn("unrelated", UserWarning)
        assert recorder.pop(ParentWarning).category is NearWarning
        assert [item.category for item in recorder] == [UserWarning]
        with pytest.raises(AssertionError):
            recorder.pop(OSError)
        assert [item.category for item in recorder] == [UserWarning]
