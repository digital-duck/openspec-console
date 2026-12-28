// The Console's permission check inside Pi. Every call that is not plainly reading is put to the Console, which decides;
// without an explicit yes it is blocked. The Console's runner loads this with `-e`, alone (`--no-extensions`), and sends no
// prompt unless the marker command below is there.
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import { Type } from "typebox";

const FREE = new Set(["read", "grep", "find", "ls", "AskUserQuestion"]); // the question tool asks by itself

async function askConsole(ctx: any, tool: string, input: unknown): Promise<any> {
	try {
		const reply = await ctx.ui.input("openspec-console", JSON.stringify({ tool, input }));
		return reply ? JSON.parse(reply) : undefined;
	} catch {
		return undefined;
	}
}

const Question = Type.Object({
	question: Type.String({ description: "The question, in full" }),
	header: Type.Optional(Type.String({ description: "A very short label" })),
	options: Type.Array(Type.Object({ label: Type.String(), description: Type.Optional(Type.String()) })),
	multiSelect: Type.Optional(Type.Boolean()),
});

export default function (pi: ExtensionAPI) {
	pi.registerCommand("openspec-console-gate", {
		description: "Present when the Console's permission check is loaded",
		handler: async () => {},
	});

	pi.on("tool_call", async (event, ctx) => {
		if (FREE.has(event.toolName)) return undefined;
		const reply = await askConsole(ctx, event.toolName, event.input);
		if (reply?.allow === true) return undefined;
		return { block: true, reason: reply?.message || "the user denied this" };
	});

	pi.registerTool({
		name: "AskUserQuestion",
		label: "Ask the user",
		description: "Ask the Console user when a decision is theirs to make, and wait for the answer.",
		parameters: Type.Object({ questions: Type.Array(Question) }),
		executionMode: "sequential",
		async execute(_id, params, _signal, _onUpdate, ctx) {
			const reply = await askConsole(ctx, "AskUserQuestion", params);
			const text = reply?.allow ? JSON.stringify(reply.input?.answers ?? {}) : "the user did not answer";
			return { content: [{ type: "text", text }], details: {} };
		},
	});
}
