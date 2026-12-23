# Study directory and the `study` tools

> Audience: an AI agent working in this folder; read before any work here.
> `study agent <operator>` installs this text into the operator file (`CLAUDE.md`, `AGENTS.md`, …)
> and the skills from `.digest/skills/` into `.claude/skills/` or `.agents/skills/`.

Talk to the user and write `NOTES.md` in Russian. Tool output is Russian as well.

## Layout

- `.digest/` — the tools (Python, stdlib only) and their settings: `study` (TUIS = Moodle),
  `gitverse`, `sourcecraft`, `rutube`, `labrelease`. `study setup` puts all five into
  `~/.local/bin`; otherwise run `python3 .digest/<command>` from the study root (Windows: `py`).
  Settings and tokens: `.digest/config.env`, outside git.
- `<course>/` — one folder per tracked course (`CODE <id> <folder>` in `config.env`):
  - `NOTES.md` — what is known about the course: teacher, submission format, deadlines, findings.
  - `stash/` — course materials from TUIS (`study files <course> --pull`).
  - `screencast` courses: the course repository (only the work itself, the teacher reviews it)
    and `tuis/` next to it (screencast links, answer draft).
  - `direct` courses: `labNN/` with the work and the files to hand in.

## Submission profiles

Every course has `FLOW <id> screencast|direct` in `config.env` (`study courses` shows it,
`study courses --setup` writes it). `study task <course> <NN>` prints the profile and its skill.

- `screencast` — the lab is done on camera: course repo from the teacher's template, git-flow,
  release with files on GitVerse and SourceCraft, Rutube videos, answer with links.
- `direct` — the answer goes straight into TUIS: text and/or files, whatever the assignment takes.

## Skills

| Skill | Use when |
|-------|----------|
| `study-digest` | the scheduled morning digest, or the user asks for the study summary |
| `study-task` | "what about lab N", preparing an assignment, reading a new handout |
| `study-lab` | doing and handing in a `direct` work (default report: Word, GOST 7.32) |
| `lab-release-with-screencasts` | a `screencast` lab: report, release, videos, answer |
| `study-course` | a new course, or the digest line «Без папки (файлы не скачиваются)» |
| `study-update` | the digest ends with «Обновление study: …» or «Блок агента … устарел» |

## Commands

Every command has `--help`; `--json` before or after the command name gives the same data.

| Command | What it does |
|---------|--------------|
| `study state [--pull] [--no-save] [--since X]` | the digest as markdown: deadlines with TUIS state, grades, notifications, new course files, «Горит»; `--pull` downloads new files into `stash/` |
| `study task <course> <NN\|id\|cmid>` | one assignment: full text, deadline, what it accepts, answer state, grade, feedback, profile and skill, files on disk, matching `stash/` files |
| `study assigns [--course <c>]` · `grades` · `calendar` · `status <id>` | assignments, grades, deadlines, answer state |
| `study files [<course>] [--pull\|--all\|--force]` | course files: new since last run, download |
| `study submit <id> [--text F] [--attach F…] --confirm` | send an answer; without `--confirm` prints the plan and checks it against the assignment settings |
| `study courses [--setup]` · `me` · `functions` · `call <fn> k=v` | courses and folders, token owner, raw Moodle calls |
| `study agent [operator…]` · `update [--check\|--yes]` · `setup` | install instructions and skills, update the tools, first-time setup |
| `gitverse` / `sourcecraft` `releases\|release\|update\|asset\|api` | releases; run inside the course repo |
| `rutube me\|video\|edit\|playlist …\|upload … --confirm` | own videos, playlists, upload |
| `labrelease publish NN [--confirm]` · `labrelease answer NN` | release a screencast lab on both hostings, compose the TUIS answer; run inside the course repo |

## Moodle quizzes

- Find IDs with `study quiz list --course <course> --with-attempts --json`.
  Read grades with `study quiz grades --course <course> [quizid ...] --json`.
  An absent grade does not mean an attempt is unfinished.
- Use `study quiz status <quizid>` to check access and attempts without starting one.
  Check `can_start` for new attempts. Confirm the account with `study me`. A Moodle quiz ID is not the course module ID
  from the browser URL.
- For an authorized attempt, use `study quiz start <quizid> --confirm`, then
  `study quiz page <attemptid> <page> --json` (resume at `attempt.currentpage`).
  Inspect every `inspect_slots` entry. Open the local `images[].path` files, matching
  each `[img:N]` within its slot; letters and alt text are not substitutes for the image.
  View transparent diagrams on white as well: black arrows and labels may otherwise
  disappear. For example: `convert input.png -background white -alpha remove output.png`.
  Read `html` for `inspect_html` (tables, formulas, embedded controls, media). If
  `missing_images` is nonempty or content is unclear, check `page --raw` and the authorized
  Moodle view while time allows. Save known answers first. Do not silently skip unresolved
  slots, advance past them or submit a partial attempt without the user's authorization.
  Map slots to option IDs (array for multiple) or strings for shortanswer and simple
  numerical questions. For a complete page use
  `study quiz answer <attemptid> --page <page> --revision <revision> --answers - --next --confirm --json`
  (stdin JSON). This verifies all saved answers and returns the next page under `page`;
  inspect it as above and use its own revision. For partial saves or to stay on the page
  replace `--next` with `--verify`. On conflict or failure check the stage and current
  page, reread and reconcile before retrying. For manual navigation check saved answers
  before `study quiz advance <attemptid> <nextpage> --confirm`.
  Stop advancing at `nextpage=-1`; sequential quizzes may forbid going back.
  For unsupported question types, use `page --raw` and the
  exact Moodle form fields without `--page`. See `docs/cli.md`, «Moodle quizzes».
- For a new authorized attempt, run `study quiz pace <quizid> <attemptid> --json` once
  after starting. Use its absolute slot checkpoints for page saves and `target_at`
  for submission. Do not restart the clock after reading or solving a page. Skip
  elapsed waits and never delay past Moodle's deadline.
- Read `study quiz summary <attemptid>` before finalizing with
  `study quiz answer <attemptid> --finish --confirm`. Verify the resulting attempt state.
  Starting, saving, advancing and finalizing are writes: do only what the user authorized.
  After an ambiguous write, check state before retrying. Do not bypass access restrictions.

## Rules

- Nothing leaves the machine without the user's explicit "yes": `study submit`, `rutube upload`
  and `labrelease publish` are public or irreversible. Run them without `--confirm`, show the
  plan, wait, then repeat with `--confirm`.
- Never print tokens or copy them into notes or files. On `invalidtoken` the user issues a new
  Moodle token and runs `study setup` themselves.
- To look at the digest while debugging, use `study state --no-save`: a plain run moves the
  snapshot and the morning digest loses "new since last run".
- The course repository holds only the work. Service files (`tuis/`, drafts, links) live beside
  it and are not mentioned in the course `.gitignore`.
- Work recorded on screencast is performed by the user. Prepare the environment, reports,
  slides and uploads; do not run ahead.
- Before working on a course read its `NOTES.md`; after each work or finding, append to it.
- A refusal from `study submit` (closed, locked, restricted, wrong files) is final: report it,
  do not work around it.
- A bug in the tools: an issue or PR at github.com/nowherewashere/study-digest. Do not edit
  `.digest/` locally — `study update` is `git pull --ff-only` and stops on local commits.

## References

`.digest/docs/`: `cli.md` — every command, `--json` fields, exit codes; `configuration.md` —
`config.env`, tokens, courses, snapshot, updates; `daily-digest.md` — setting up the morning
task; `tuis-api.md`, `hosting-api.md` — the APIs.
