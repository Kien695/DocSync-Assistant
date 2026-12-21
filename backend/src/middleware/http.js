export const maxMessageLength = 2_000;

export class HttpError extends Error {
  constructor(status, code, message) {
    super(message);
    this.status = status;
    this.code = code;
  }
}

export function validateChat(req, res, next) {
  if (req.get("Content-Type")?.split(";")[0].trim().toLowerCase() !== "application/json") {
    return next(new HttpError(415, "UNSUPPORTED_CONTENT_TYPE", "Send a JSON request."));
  }
  const body = req.body;
  if (!body || Array.isArray(body) || typeof body !== "object" ||
      Object.keys(body).some((key) => key !== "message")) {
    return next(new HttpError(400, "INVALID_REQUEST", "Send an object containing only message."));
  }
  if (typeof body.message !== "string" || !body.message.trim()) {
    return next(new HttpError(400, "INVALID_MESSAGE", "message must be a non-empty string."));
  }
  if (body.message.length > maxMessageLength) {
    return next(new HttpError(400, "MESSAGE_TOO_LONG", `message must be at most ${maxMessageLength} characters.`));
  }
  res.locals.message = body.message.trim();
  return next();
}

export function handleErrors(logger) {
  return (error, req, res, next) => {
    if (res.headersSent) return next(error);
    let publicError = error;
    if (error.type === "entity.too.large") {
      publicError = new HttpError(413, "PAYLOAD_TOO_LARGE", "Request body exceeds 8 KiB.");
    } else if (error.type === "entity.parse.failed") {
      publicError = new HttpError(400, "INVALID_JSON", "Request body is not valid JSON.");
    } else if (error.status === 415 && !(error instanceof HttpError)) {
      publicError = new HttpError(415, "UNSUPPORTED_ENCODING", "Unsupported request body encoding.");
    } else if (!(error instanceof HttpError)) {
      publicError = new HttpError(500, "INTERNAL_ERROR", "An unexpected error occurred.");
    }
    if (publicError.status >= 500 || publicError.status === 429) {
      logger.error("Backend request failed", { status: publicError.status, code: publicError.code });
    }
    return res.status(publicError.status).json({
      success: false,
      error: { code: publicError.code, message: publicError.message },
    });
  };
}
