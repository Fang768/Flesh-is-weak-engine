# 跑团机器人（NoneBot2）镜像
# 构建上下文 = nexus-bot/ 根目录，见 docker-compose.yml 的 context: ..
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    TZ=Asia/Shanghai

WORKDIR /app

# 先装依赖，利用层缓存
COPY deploy/requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -i https://mirrors.aliyun.com/pypi/simple/ \
        -r /app/requirements.txt

# 再拷代码（.dockerignore 里排除了 .venv / data / logs / 测试缓存 / .env）
COPY bot.py /app/
COPY core /app/core
COPY cyberpunk /app/cyberpunk
COPY engine /app/engine
COPY maps /app/maps
COPY plugins /app/plugins
COPY story /app/story

# rules/ 以只读卷挂到 /rules（代码里用 parents[2] 解析，容器内即 /rules）
RUN mkdir -p /app/data

EXPOSE 8080
CMD ["python", "bot.py"]
