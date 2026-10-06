"""驗證 pop 優先精確類別而非更早出現的子類。"""
import warnings

from recwarn_compat import load_warnings_recorder


class BaseWarning(Warning):
    pass


class ChildWarning(BaseWarning):
    pass


class DeepWarning(ChildWarning):
    pass


def test_pop_prefers_exact_warning_category() -> None:
    recorder_type = load_warnings_recorder().WarningsRecorder
    with recorder_type(_ispytest=True) as recorder:
        warnings.warn("deep", DeepWarning)
        warnings.warn("base", BaseWarning)
        warnings.warn("child", ChildWarning)

        popped = recorder.pop(BaseWarning)
        assert popped.category is BaseWarning
        assert [item.category for item in recorder] == [DeepWarning, ChildWarning]