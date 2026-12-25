import { fileURLToPath } from "node:url";
import { resolve } from "node:path";

const ASSISTANT = fileURLToPath(new URL("../../../", import.meta.url));

export const config = {
  port: Number(process.env.ASSISTANT_PORT ?? 3100),
  host: process.env.ASSISTANT_HOST ?? "127.0.0.1",
  finpilotUrl: (process.env.FINPILOT_URL ?? "http://127.0.0.1:8000").replace(/\/$/, ""),
  library: resolve(process.env.ASSISTANT_LIBRARY ?? `${ASSISTANT}library`),
  web: resolve(process.env.ASSISTANT_WEB ?? `${ASSISTANT}web/dist`),
  modelCache: resolve(process.env.ASSISTANT_MODEL_CACHE ?? `${ASSISTANT}.model-cache`),
  anthropicKey: process.env.FINPILOT_ANTHROPIC_API_KEY ?? "",
  llmModel: process.env.FINPILOT_LLM_MODEL ?? "claude-sonnet-5-6",
};
