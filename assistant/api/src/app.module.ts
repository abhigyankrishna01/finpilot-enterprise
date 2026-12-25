import { existsSync, readFileSync } from "node:fs";
import {
  BadRequestException, Body, Controller, Get, HttpCode, HttpException, Module, NotFoundException, Param,
  type PipeTransform, Post, Req, UseGuards,
} from "@nestjs/common";
import { z } from "zod";
import { AssistantService, EMBEDDER, LIBRARY, type LoadEmbedder, type Reply, WRITER } from "./assistant.service.js";
import { ClaudeWriter } from "./answer/claude.js";
import { FinPilot, SignedIn, type User } from "./auth/finpilot.js";
import { config } from "./config.js";
import { Library, type LibraryDocument } from "./library/library.js";
import { MiniLmEmbedder } from "./search/embedder.js";
import { METHODS } from "./search/search.js";

const Ask = z.object({
  question: z.string().trim().min(3, "Ask a question first").max(500, "Keep the question under 500 characters"),
  documentId: z.string().max(20).optional(),
  method: z.enum(METHODS).default("vector"), // the best of the three in library/results.json
});
const Login = z.object({ username: z.string().max(64), password: z.string().max(200) });

class Checked<T> implements PipeTransform<unknown, T> {
  constructor(private readonly schema: z.ZodType<T>) {}
  transform(value: unknown): T {
    const result = this.schema.safeParse(value);
    if (!result.success) throw new BadRequestException(result.error.issues[0]?.message ?? "Not valid");
    return result.data;
  }
}

@Controller("api")
export class SessionController {
  constructor(private readonly finpilot: FinPilot) {}

  @Post("login")
  @HttpCode(200)
  async login(@Body(new Checked(Login)) body: z.infer<typeof Login>): Promise<unknown> {
    const response = await this.finpilot.call("/auth/login", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
    });
    if (!response.ok) throw new HttpException("Wrong username or password", response.status);
    return response.json();
  }

  /** Empty in production: FinPilot only lists demo users in demo mode. */
  @Get("demo-users")
  async demoUsers(): Promise<unknown> {
    const response = await this.finpilot.call("/demo-users");
    return response.ok ? response.json() : [];
  }
}

@Controller("api")
@UseGuards(SignedIn)
export class AssistantController {
  constructor(private readonly assistant: AssistantService) {}

  @Get("me")
  me(@Req() request: { user: User }): User {
    return request.user;
  }

  @Post("ask")
  @HttpCode(200)
  ask(@Body(new Checked(Ask)) body: z.infer<typeof Ask>): Promise<Reply> {
    if (body.documentId) this.find(body.documentId);
    return this.assistant.ask(body.question, body.method, body.documentId);
  }

  @Get("documents")
  documents(): Pick<LibraryDocument, "id" | "title" | "vendor">[] {
    return this.assistant.library.documents.map(({ id, title, vendor }) => ({ id, title, vendor }));
  }

  @Get("documents/:id")
  document(@Param("id") id: string): LibraryDocument {
    return this.find(id);
  }

  @Get("evaluation")
  evaluation(): unknown {
    const file = `${config.library}/results.json`;
    if (!existsSync(file)) throw new NotFoundException("Search has not been measured yet");
    return JSON.parse(readFileSync(file, "utf8"));
  }

  private find(id: string): LibraryDocument {
    const found = this.assistant.library.document(id);
    if (!found) throw new NotFoundException("No such document");
    return found;
  }
}

@Controller()
export class HealthController {
  constructor(private readonly assistant: AssistantService) {}

  @Get("healthz")
  health(): { status: string; vectors: string } {
    return { status: "ok", vectors: this.assistant.vectors };
  }
}

@Module({
  controllers: [SessionController, AssistantController, HealthController],
  providers: [
    FinPilot,
    SignedIn,
    AssistantService,
    { provide: LIBRARY, useFactory: () => Library.fromFolder(config.library) },
    {
      provide: WRITER,
      useFactory: () => (config.anthropicKey ? ClaudeWriter.create(config.anthropicKey, config.llmModel) : null),
    },
    { provide: EMBEDDER, useValue: (() => MiniLmEmbedder.load(config.modelCache)) satisfies LoadEmbedder },
  ],
})
export class AppModule {}
