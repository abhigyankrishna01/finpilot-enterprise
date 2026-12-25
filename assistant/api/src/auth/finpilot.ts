import { createHash } from "node:crypto";
import {
  type CanActivate,
  type ExecutionContext,
  ForbiddenException,
  Injectable,
  ServiceUnavailableException,
  UnauthorizedException,
} from "@nestjs/common";
import type { Request } from "express";
import { config } from "../config.js";

export interface User {
  username: string;
  name: string;
  role: string;
  permissions: string[];
}

const REMEMBER_MS = 30_000;

/** FinPilot owns users, passwords and roles. This service asks it and stores none of them. */
@Injectable()
export class FinPilot {
  private readonly seen = new Map<string, { user: User; until: number }>();

  async call(path: string, init: RequestInit = {}): Promise<Response> {
    try {
      return await fetch(`${config.finpilotUrl}/api${path}`, { ...init, signal: AbortSignal.timeout(5000) });
    } catch {
      throw new ServiceUnavailableException("FinPilot cannot be reached, so nobody can sign in");
    }
  }

  /** A revoked user keeps access for at most 30 seconds. */
  async user(token: string): Promise<User> {
    const key = createHash("sha256").update(token).digest("hex");
    const known = this.seen.get(key);
    if (known && known.until > Date.now()) return known.user;
    this.seen.delete(key);
    const response = await this.call("/me", { headers: { Authorization: `Bearer ${token}` } });
    if (response.status === 401) throw new UnauthorizedException("Sign in again");
    if (!response.ok) throw new ServiceUnavailableException("FinPilot could not check who you are");
    const user = (await response.json()) as User;
    if (this.seen.size > 1000) this.seen.clear();
    this.seen.set(key, { user, until: Date.now() + REMEMBER_MS });
    return user;
  }
}

@Injectable()
export class SignedIn implements CanActivate {
  constructor(private readonly finpilot: FinPilot) {}

  async canActivate(context: ExecutionContext): Promise<boolean> {
    const request = context.switchToHttp().getRequest<Request & { user?: User }>();
    const token = /^Bearer (\S+)$/.exec(request.headers.authorization ?? "")?.[1];
    if (!token) throw new UnauthorizedException("Sign in first");
    request.user = await this.finpilot.user(token);
    if (!request.user.permissions.includes("view")) throw new ForbiddenException("Your role cannot read contracts");
    return true;
  }
}
