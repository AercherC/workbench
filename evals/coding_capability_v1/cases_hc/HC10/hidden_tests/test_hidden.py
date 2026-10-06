"""覆蓋多次 clear 與每次清理後的新 warning。"""
import warnings
from recwarn_compat import load_warnings_recorder


def test_repeated_clear_keeps_capture_list_live() -> None:
    recorder_type = load_warnings_recorder().WarningsRecorder
    with recorder_type(_ispytest=True) as recorder:
        warnings.warn("first", UserWarning)
        recorder.clear()
        warnings.warn("second", RuntimeWarning)
        assert len(recorder) == 1
        recorder.clear()
        warnings.warn("third", DeprecationWarning)
        assert len(recorder) == 1
        assert str(recorder[0].message) == "third"