# Project Guardrails

## Storage layout and approval

- Do not change storage locations, folder structure, runtime paths, mount points, or database path references without Martin's explicit approval for the exact proposed change.
- Before proposing a storage-path change, explain the cause, affected paths, migration impact, rollback plan, and expected disk usage; wait for approval before editing configuration or data.
- Thumbnail files must remain on the NAS under `/Users/martinclaw/nas/ai-photo-data/thumbs`. Do not place thumbnail caches on the Mac mini's local disk unless Martin explicitly approves that exception.
- An interactive shell or SSH session being able to write the NAS path does not prove that a `launchd` service can write it. Diagnose the actual service process identity, execution context, mount visibility, macOS privacy permissions, and logs before changing storage design.
- Never use a storage relocation as an implicit workaround for a permissions failure.

## Runtime service management and approval

- The approved production runtime mode for this project (Martin's decision, 2026-11-30) is service-hub managing the six `dev.ai-photo.*` LaunchAgents in `gui/501` (`~/Library/LaunchAgents/dev.ai-photo.*.plist`, declared in service-hub `config/services.json`). The sixth agent, `dev.ai-photo.planner27b` (the 27B query-planner route on port 18085, ~17 GB resident), was added on 2026-12-09 with Martin's approval as an experiment; the system planner route stays on the 8B (`dev.ai-photo.planner`, port 18084) unless switched in 系统设置 → AI 服务. `scripts/svc.sh` is the interactive/dev mode only. The earlier rollback from `launchd` to `svc.sh` is superseded.
- Do not create or use LaunchAgents, LaunchDaemons, `launchctl submit`, or temporary `*-codex-*-recovery` / `*-recovery` jobs for any project service outside service-hub's `config/services.json`. Do not add a root-owned NAS mount daemon: NAS shares are user-session mounts (`/Users/martinclaw/nas/...`, mounted by martinclaw); launchd jobs can read them because `/bin/bash`, the agents' TCC responsible process, holds Full Disk Access. A root-mounted SMB share is TCC-exempt but macOS smbfs denies it to every non-root user, so it never works for these services.
- Do not start, stop, restart, replace, recover, or change the ownership or execution context of any running service without Martin's explicit approval for the exact service and exact action. A report that a service is unavailable is not permission to recover it automatically.
- When a runtime problem is reported, perform read-only diagnosis first, report the actual process identity, parent/coalition, launch context, port owner, mount visibility, and relevant logs, then present the proposed commands and wait for approval before changing runtime state.
- A process command containing `scripts/ai-photo-runner.sh`, a matching `.run/*.pid` file, a successful `svc.sh status` result, or a loaded `dev.ai-photo.*` job does not by itself prove that the service is in the approved service-hub mode. Check for submitted launchd jobs and the real macOS execution context before making that claim.
- Never introduce a temporary recovery mechanism merely to make a service stay alive. If an approved service cannot remain running, stop and ask Martin how to proceed.
