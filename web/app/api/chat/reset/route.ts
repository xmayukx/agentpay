import { toAssistant } from "@/lib/server/chat";

export const POST = (request: Request) => toAssistant(request, "/chat/reset");
