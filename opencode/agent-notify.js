// opencode adapter: link this file into ~/.config/opencode/plugins/.
import { spawn } from "node:child_process"
import { realpathSync } from "node:fs"
import { dirname, join } from "node:path"
import { fileURLToPath } from "node:url"

// realpath: the script sits next to the real file, not next to the link.
const here = dirname(realpathSync(fileURLToPath(import.meta.url)))
const script = join(here, "..", "scripts", "notify.py")

const notify = (payload) => {
  const child = spawn("python3", [script, "--agent", "opencode"], {
    stdio: ["pipe", "ignore", "ignore"],
  })
  child.on("error", () => {})
  child.stdin.on("error", () => {})
  child.stdin.end(JSON.stringify(payload))
}

export const AgentNotify = async ({ client, directory }) => ({
  event: async ({ event }) => {
    const id = event.properties?.sessionID
    const base = { cwd: directory, session_id: id }

    if (event.type === "permission.asked" || event.type === "permission.updated") {
      notify({ ...base, hook_event_name: "Notification", message: "Permission needed" })
    } else if (event.type === "session.idle") {
      // Subagents run in child sessions; only the main one finishing matters.
      const session = await client.session.get({ path: { id } }).catch(() => undefined)
      if (session?.data?.parentID) return
      notify({ ...base, hook_event_name: "Stop", last_assistant_message: session?.data?.title })
    }
  },
})
