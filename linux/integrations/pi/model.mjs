// Loaded only for Open from TiinyOS. The grant belongs to this launch.
export default function (pi) {
  registerTiiny(pi, "$TIINY_CLI_MODEL_KEY");
}

export function registerTiiny(pi, apiKey) {
  pi.registerProvider("hardware-box", {
    name: "Tiiny",
    baseUrl: process.env.TIINY_PI_MODEL_ENDPOINT,
    apiKey,
    api: "openai-completions",
    models: [{
      id: "default", name: "default", reasoning: false, input: ["text"],
      contextWindow: 131072, maxTokens: 8192,
      cost: {input: 0, output: 0, cacheRead: 0, cacheWrite: 0},
    }],
  });
}
