import { Router } from "express";
import { chat, health } from "../controllers/api.js";
import { validateChat } from "../middleware/http.js";

export function createApiRouter(geminiService) {
  const router = Router();
  router.get("/health", health);
  router.post("/chat", validateChat, chat(geminiService));
  return router;
}
