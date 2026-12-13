# Chạy CRM trên Hugging Face Space (loại Docker, gói CPU miễn phí).
# Chép file này vào Space (tên file: Dockerfile). Mã nguồn lấy từ GitHub lúc build;
# biến môi trường (KiotViet, DATABASE_URL, ADMIN_PASSWORD…) đặt ở Space → Settings → Variables and secrets.
# Lấy bản mới nhất từ GitHub: Space → Settings → Factory rebuild.
# Ổ đĩa của Space bị xoá khi khởi động lại → CRM tự nạp lại dữ liệu từ bản sao lưu Postgres (DATABASE_URL), như trên Render.
FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates && rm -rf /var/lib/apt/lists/*
RUN useradd -m -u 1000 user
USER user
ENV HOME=/home/user PATH=/home/user/.local/bin:$PATH PYTHONUNBUFFERED=1 DB_PATH=data/crm.db
WORKDIR /home/user
RUN git clone --depth 1 https://github.com/TruongMinh2206/CRMKiot.git app
WORKDIR /home/user/app
RUN pip install --no-cache-dir --user -r requirements.txt && mkdir -p data
EXPOSE 7860
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "7860", "--proxy-headers", "--forwarded-allow-ips=*"]
