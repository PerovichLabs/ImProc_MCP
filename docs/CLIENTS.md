# Set up a client

The server runs on the computer that holds the images. A client (the program with the chat window) starts it by its full
path and talks to it over standard input and output. Install ImProc and the server first ([README](../README.md),
"Install"), then add the server to **one** client below.

In every example, replace two things:

| | Windows | Linux and macOS |
|---|---|---|
| the program | `C:\miniforge3\envs\lmproc\Scripts\improc-mcp.exe` | `/path/to/conda/envs/lmproc/bin/improc-mcp` |
| the folder it may use | `D:\microscopy` | `/path/to/microscopy` |

For more folders, repeat `--root` with each one. Every folder must exist. The results need a folder that does not lie inside
the folder with the source images: name a second one for them, or give images and results a subfolder each in one folder.
Name the folders you need and no more: everything in them can be read through the server ([SECURITY.md](../SECURITY.md)). In JSON, every backslash is written twice.

Then ask the client: **"Call improc_environment and tell me whether anything is missing."** The answer must hold
`"ok": true`.

These pages change often. The commands and files below were read in the makers' own documentation on 23 December 2026.
What was also tried with this server says so.

## Claude Desktop (Windows, macOS, Linux)

*Tried with versions 19.56994.1.0 and 20.3155.1.0 on Windows, with the extension file ([README](../README.md), "Claude Desktop
extension"): three runs, which went on after Claude Desktop was closed. The second then crashed in the step `analyse`, for a fault
of this server that is corrected since. The way with the configuration file, below, was not tried, nor was macOS or Linux.*

Open Settings, Developer, Edit Config, or open the file:

- Windows: `%APPDATA%\Claude\claude_desktop_config.json`
- macOS: `~/Library/Application Support/Claude/claude_desktop_config.json`
- Linux: `~/.config/Claude/claude_desktop_config.json`

```json
{
  "mcpServers": {
    "improc": {
      "command": "C:\\miniforge3\\envs\\lmproc\\Scripts\\improc-mcp.exe",
      "args": ["--root", "D:\\microscopy"]
    }
  }
}
```

If the file already has content, add the `improc` entry and keep the rest. Quit Claude Desktop completely, not only its
window, and start it again.

If the server does not appear on Windows: some installations of Claude Desktop (MSIX packages) are reported by users to
read
`%LOCALAPPDATA%\Packages\Claude_pzs8sxrjxfjjc\LocalCache\Roaming\Claude\claude_desktop_config.json` instead
([report](https://github.com/anthropics/claude-code/issues/26073)). Put the same entry there. The log of the server is
`mcp-server-improc.log`, in `%APPDATA%\Claude\logs` or `%LOCALAPPDATA%\Claude\logs` on Windows, `~/Library/Logs/Claude`
on macOS and `~/.config/Claude/logs` on Linux.

Source: [modelcontextprotocol.io](https://modelcontextprotocol.io/docs/develop/connect-local-servers),
[support.claude.com](https://support.claude.com/en/articles/10949351-getting-started-with-local-mcp-servers-on-claude-desktop)

## Claude Code

*Tried with version 2.1.357 on Linux: whole conversions, and a conversion that went on after Claude Code had ended.*

```bat
claude mcp add --scope user improc -- C:\miniforge3\envs\lmproc\Scripts\improc-mcp.exe --root D:\microscopy
```

The `--` is needed: it separates the options of Claude Code from the command of the server. In the Command Prompt the line
works as it is. In PowerShell write `'--'`, with the quotes: when Claude Code was installed with npm, PowerShell removes a bare
`--`, and the line ends with `unknown option '--root'`. `--scope user` makes the server available in all your projects.

Check it with `/mcp` inside Claude Code, or with `claude mcp list`. Remove it with `claude mcp remove improc`.

To let the tools that only read run without a question, add this to `~/.claude/settings.json`:

```json
{
  "permissions": {
    "allow": [
      "mcp__improc__improc_environment",
      "mcp__improc__improc_check_sources",
      "mcp__improc__improc_job_status",
      "mcp__improc__improc_job_result",
      "mcp__improc__improc_list_jobs",
      "mcp__improc__improc_read_records",
      "mcp__improc__improc_verify_output"
    ]
  }
}
```

Source: [code.claude.com](https://code.claude.com/docs/en/mcp)

## VS Code with GitHub Copilot, and GitHub Copilot CLI

*Copilot CLI 1.0.129 on Linux stores and lists the entry. No conversion was run with either.*

Both read `~/.copilot/mcp-config.json` in your home folder:

```json
{
  "mcpServers": {
    "improc": {
      "type": "stdio",
      "command": "C:\\miniforge3\\envs\\lmproc\\Scripts\\improc-mcp.exe",
      "args": ["--root", "D:\\microscopy"],
      "tools": ["*"]
    }
  }
}
```

Copilot CLI writes it for you:

```bat
copilot mcp add improc -- C:\miniforge3\envs\lmproc\Scripts\improc-mcp.exe --root D:\microscopy
```

In PowerShell write `'--'` here too, with the quotes.

In VS Code you can also select the Copilot harness in a chat, run **Chat: Open Customizations** from the Command Palette
and choose **MCP Servers**, **Add Server**. The file `.vscode/mcp.json` and the command `code --add-mcp` belong to an older
way that VS Code will remove in February 2027. An organization can switch MCP servers off.

Source: [code.visualstudio.com](https://code.visualstudio.com/docs/agents/reference/mcp-configuration),
[docs.github.com](https://docs.github.com/en/copilot/how-tos/copilot-cli/customize-copilot/add-mcp-servers)

## Cursor (Grok Build since December 2026)

*Not tried with this server.*

`~/.cursor/mcp.json` for all projects, or `.cursor/mcp.json` in one:

```json
{
  "mcpServers": {
    "improc": {
      "type": "stdio",
      "command": "C:\\miniforge3\\envs\\lmproc\\Scripts\\improc-mcp.exe",
      "args": ["--root", "D:\\microscopy"]
    }
  }
}
```

If the server does not start, open the Output panel and select "MCP Logs".

Source: [docs.grok.com](https://docs.grok.com/build/agents-window/mcp.md)

## OpenAI Codex CLI

*Version 0.180.0 on Linux stores and lists the entry. No conversion was run.*

```bat
codex mcp add improc -- C:\miniforge3\envs\lmproc\Scripts\improc-mcp.exe --root D:\microscopy
```

or in `~/.codex/config.toml` (on Windows `%USERPROFILE%\.codex\config.toml`):

```toml
[mcp_servers.improc]
command = 'C:\miniforge3\envs\lmproc\Scripts\improc-mcp.exe'
args = ['--root', 'D:\microscopy']
startup_timeout_sec = 30
tool_timeout_sec = 300
default_tools_approval_mode = "writes"
```

With `"writes"`, Codex asks only before the tools that are not marked as reading only.

Source: [learn.chatgpt.com](https://learn.chatgpt.com/docs/extend/mcp?surface=cli)

## Gemini CLI (organizations)

*Version 0.74.1 on Linux starts the server and shows it as connected. No conversion was run.*

```bat
gemini mcp add -s user improc C:\miniforge3\envs\lmproc\Scripts\improc-mcp.exe -- --root D:\microscopy
```

Servers start only in a folder that you trust. Do not set `"trust": true` for this server: it writes files. Personal
Google accounts use Antigravity CLI since June 2026; it reads the same `mcpServers` entry from
`~/.gemini/config/mcp_config.json` (not tried).

Source: [Gemini CLI documentation](https://github.com/google-gemini/gemini-cli/blob/main/docs/tools/mcp-server.md)

## MCP Inspector (to look at the tools without a model)

*Tried with version 2.20.0 on Linux.*

```bat
npx @modelcontextprotocol/inspector C:\miniforge3\envs\lmproc\Scripts\improc-mcp.exe --root D:\microscopy
```

Without a browser:

```bat
npx @modelcontextprotocol/inspector --cli C:\miniforge3\envs\lmproc\Scripts\improc-mcp.exe --root D:\microscopy --method tools/list
```

Source: [Inspector documentation](https://github.com/modelcontextprotocol/inspector/blob/main/docs/mcp-server-configuration.md)

## Clients that cannot use it

A chat in a web browser or on a phone runs on another computer and cannot start a program on yours. Use a client that is
installed on the computer with the images.

## How long a call takes

A tool that starts ImProc answers after 20 seconds by default and after 50 at most, plus the time to start the job; the
conversion goes on in the background. No client limit has to be raised for a long conversion. Ask for the state again
when you like, also after the client was closed.
