/** Downloads the embedding model ahead of time, so a container can start without the internet. */
import { config } from "../config.js";
import { MiniLmEmbedder } from "./embedder.js";

const [vector] = await (await MiniLmEmbedder.load(config.modelCache)).embed(["ready"]);
console.log(`Embedding model ready, ${vector?.length} dimensions`);
