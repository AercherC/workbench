"""驗證 clear 後仍持續記錄同一 context 中的新 warning。"""
import warnings
from recwarn_compat import load_warnings_recorder


def test_clear_keeps_active_capture_connected() -> None:
    recorder_type = load_warnings_recorder().WarningsRecorder
    with recorder_type(_ispytest=True) as recorder:
        warnings.warn("before clear", UserWarning)
        assert len(recorder) == 1
        recorder.clear()
        assert len(recorder) == 0
        warnings.warn("after clear", RuntimeWarning)
        assert len(recorder) == 1
        assert recorder[0].category is RuntimeWarning