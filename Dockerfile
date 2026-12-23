FROM python:3.13-slim
WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir ".[postgres,llm]" \
 && useradd --create-home finpilot && mkdir var && chown finpilot var
USER finpilot
EXPOSE 8000
CMD ["finpilot", "serve", "--host", "0.0.0.0"]
