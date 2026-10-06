"""验证精确类别优先级与最近子类选择。"""
import warnings
from recwarn_compat import load_warnings_recorder


class RootWarning(Warning):
    pass


class NearWarning(RootWarning):
    pass


class DeepWarning(NearWarning):
    pass


class FirstBranchWarning(RootWarning):
    pass


class SecondBranchWarning(RootWarning):
    pass


def test_pop_prefers_exact_and_keeps_sibling_warnings() -> None:
    recorder_type = load_warnings_recorder().WarningsRecorder
    with recorder_type(_ispytest=True) as recorder:
        warnings.warn("first", FirstBranchWarning)
        warnings.warn("root", RootWarning)
        warnings.warn("second", SecondBranchWarning)
        assert recorder.pop(RootWarning).category is RootWarning
        assert [item.category for item in recorder] == [FirstBranchWarning, SecondBranchWarning]


def test_pop_chooses_nearest_subclass_when_exact_is_absent() -> None:
    recorder_type = load_warnings_recorder().WarningsRecorder
    with recorder_type(_ispytest=True) as recorder:
        warnings.warn("deep", DeepWarning)
        warnings.warn("near", NearWarning)
        assert recorder.pop(RootWarning).category is NearWarning
        assert [item.category for item in recorder] == [DeepWarning]
