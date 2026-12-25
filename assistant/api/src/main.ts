import "reflect-metadata";
import { NestFactory } from "@nestjs/core";
import type { NestExpressApplication } from "@nestjs/platform-express";
import type { NextFunction, Request, Response } from "express";
import { AppModule } from "./app.module.js";
import { config } from "./config.js";

const app = await NestFactory.create<NestExpressApplication>(AppModule);
app.disable("x-powered-by");
app.use((_: Request, response: Response, next: NextFunction) => {
  response.setHeader("Content-Security-Policy", "default-src 'self'; img-src 'self' data:; frame-ancestors 'none'");
  response.setHeader("X-Content-Type-Options", "nosniff");
  next();
});
app.useStaticAssets(config.web);
app.enableShutdownHooks();
await app.listen(config.port, config.host);
console.log(`Contract assistant is running at http://${config.host}:${config.port}`);
