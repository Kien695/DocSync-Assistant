export function health(_req, res) {
  res.json({ success: true, data: { status: "ok" } });
}

export function chat(geminiService) {
  return async (_req, res) => {
    const { answer, citations } = await geminiService.chat(res.locals.message);
    res.json({ success: true, data: { answer, citations } });
  };
}
