# 仅用于三道旧版 Python 项目的独立测试，不是 Agent 或 Langfuse 容器。
FROM python:3.8-slim@sha256:1d52838af602b4b5a831beb13a0e4d073280665ea7be7f69ce2382f29c5a613f
RUN pip install --no-cache-dir pytest==6.2.5 nose==1.3.7 python-toolbox==1.2.0 six==1.15.0 attrs==25.3.0 iniconfig==2.1.0 packaging==26.2 pluggy==1.5.0 py==1.11.0 toml==0.10.2
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
