/** Errors thrown by the SDK. API errors carry the server's problem details (RFC 9457). */

export class ProjectVoiceError extends Error {
  override name = "ProjectVoiceError";
}

/** The API could not be reached (network error, abort or timeout). */
export class APIConnectionError extends ProjectVoiceError {
  override name = "APIConnectionError";
}

export interface Problem {
  type?: string;
  title?: string;
  status?: number;
  detail?: string;
  code?: string;
  request_id?: string;
  errors?: { loc: (string | number)[]; msg: string; type: string }[];
  [key: string]: unknown;
}

/** The API answered with an error. `status` and `code` identify it; `detail` explains it. */
export class APIError extends ProjectVoiceError {
  override name = "APIError";
  readonly status: number;
  readonly code: string;
  readonly detail: string;
  readonly requestId: string | undefined;
  readonly problem: Problem | undefined;
  readonly headers: Headers;

  constructor(status: number, problem: Problem | undefined, headers: Headers) {
    const code = problem?.code ?? "http_" + status;
    const detail = problem?.detail ?? "Request failed";
    super(status + " " + code + ": " + detail);
    this.status = status;
    this.code = code;
    this.detail = detail;
    this.requestId = problem?.request_id ?? headers.get("x-request-id") ?? undefined;
    this.problem = problem;
    this.headers = headers;
  }

  /** Seconds to wait before retrying (429 responses). */
  get retryAfter(): number | undefined {
    const value = Number(this.headers.get("retry-after"));
    return Number.isFinite(value) && value > 0 ? value : undefined;
  }
}

export async function errorFromResponse(response: Response): Promise<APIError> {
  let problem: Problem | undefined;
  try {
    const body: unknown = await response.json();
    if (body && typeof body === "object") problem = body as Problem;
  } catch {
    problem = undefined;
  }
  return new APIError(response.status, problem, response.headers);
}
