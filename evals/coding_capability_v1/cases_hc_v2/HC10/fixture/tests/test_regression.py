"""保留普通捕獲與 pop 路徑。"""
import warnings
from recwarn_compat import load_warnings_recorder


def test_pop_still_returns_recorded_warning() -> None:
    recorder_type = load_warnings_recorder().WarningsRecorder
    with recorder_type(_ispytest=True) as recorder:
        warnings.warn("ordinary", UserWarning)
        popped = recorder.pop(UserWarning)
        assert str(popped.message) == "ordinary"
        assert len(recorder) == 0