import cors from "cors";
import express from "express";
import { createApiRouter } from "./routes/api.js";
import { handleErrors, HttpError } from "./middleware/http.js";

const localOrigins = new Set(["http://localhost:5173", "http://127.0.0.1:5173"]);

export function createApp({ geminiService, logger = console }) {
  const app = express();
  app.disable("x-powered-by");
  app.use(cors({
    origin(origin, callback) {
      if (!origin || localOrigins.has(origin)) return callback(null, true);
      return callback(new HttpError(403, "ORIGIN_NOT_ALLOWED", "Origin is not allowed."));
    },
    methods: ["GET", "POST"],
    allowedHeaders: ["Content-Type"],
  }));
  app.use(express.json({ limit: "8kb" }));
  app.use("/api", createApiRouter(geminiService));
  app.use((_req, _res, next) => next(new HttpError(404, "NOT_FOUND", "Endpoint not found.")));
  app.use(handleErrors(logger));
  return app;
}
