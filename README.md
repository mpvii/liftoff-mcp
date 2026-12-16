# liftoff-mcp

An MCP server for [Liftoff](https://getgymbros.com) (gymbros.com) that **reads and writes**
your training data — unlike the upstream `liftoff-export` CLI, which is export-only.

Weights are **kilograms** at the tool boundary. Liftoff stores pounds, so the server
converts on the way out and on the way back in (`weight_lb` is included for reference).

## What it can do

| Tool | Access | Notes |
| --- | --- | --- |
| `liftoff_status` | read | Auth check, API host, routine/workout counts |
| `liftoff_routines_list` | read | Names, ids, exercise and set counts, volume (kg) |
| `liftoff_routine_show` | read | Every set decoded to kg/reps/seconds |
| `liftoff_exercises_search` | read | Resolves names to Liftoff exercise ids |
| `liftoff_exercise_create` | **write** | Adds a custom exercise (dry-run unless `confirm=true`) |
| `liftoff_exercise_delete` | **write** | Removes a custom exercise by id (dry-run unless confirmed) |
| `liftoff_workouts_list` | read | Newest first, windowed, filtered by exercise |
| `liftoff_bodyweights_list` | read | Recorded bodyweights in kg |
| `liftoff_muscle_status` | read | Derived per-muscle recovery estimate (recovering / ready / untrained) |
| `liftoff_workout_log` | **write** | Logs a completed workout at the current time |
| `liftoff_nutrition_foods` | read | Saved foods and their macros per 100 g |
| `liftoff_nutrition_day` | read | One day's food diary, meal totals and goal remainder |
| `liftoff_nutrition_goals` | read | Daily calorie, protein, carb and fat goals |
| `liftoff_nutrition_log_food` | **write** | Logs a food by saved name/id or explicit macros |
| `liftoff_nutrition_delete_log` | **write** | Deletes a diary entry by id (dry-run unless confirmed) |
| `liftoff_nutrition_create_food` | **write** | Adds a custom food to the catalogue (dry-run unless confirmed) |
| `liftoff_nutrition_update_food` | **write** | Edits a custom food (partial overrides, dry-run unless confirmed) |
| `liftoff_nutrition_delete_food` | **write** | Deletes a custom food or unsaves a bookmarked one |
| `liftoff_nutrition_set_goals` | **write** | Sets the four daily macro goals (dry-run unless confirmed) |
| `liftoff_routine_create` | **write** | Creates a routine (dry-run unless `confirm=true`) |
| `liftoff_routine_update` | **write** | Full replacement (Liftoff has no partial edit) |
| `liftoff_routine_delete` | **write** | Deletes by name or id (dry-run unless `confirm=true`) |
| `liftoff_schedule_get` | read | Concrete scheduled workouts between two dates |
| `liftoff_schedule_week` | read | Recurring weekday template (Mon A / Tue B / ...) |
| `liftoff_schedule_add_workout` | **write** | Puts a saved routine on a date (dry-run unless confirmed) |
| `liftoff_schedule_add_one_off` | **write** | Adds an ad-hoc workout to a date without saving a routine |
| `liftoff_schedule_move_workout` | **write** | Moves a scheduled workout to another date |
| `liftoff_schedule_remove_workout` | **write** | Removes a scheduled workout by id |
| `liftoff_schedule_set_week` | **write** | Sets the weekday template (USER_PRESET / REST / GENERATED) |
| `liftoff_schedule_update_workout` | **write** | Edits exercises inside a scheduled session |
| `liftoff_plan_start` | **write** | Generates a Liftoff training plan (dry-run unless confirmed) |
| `liftoff_plan_edit` / `liftoff_plan_delete` | **write** | Edits or deletes a generated plan |

Every write tool returns the exact payload it would send and writes nothing until
called again with `confirm=true`. Destructive changes are always previewed first.

### Muscle recovery (derived, not Liftoff's)

Liftoff's API has no soreness or readiness query — the app's bodygraph is a
per-post PNG (`PostMedia` type `bodygraph`, surfaced as `bodygraph_url` on each
workout) and no tRPC procedure we could find returns a muscle state. So
`liftoff_muscle_status` estimates it locally: your logged workouts are mapped
through `src/liftoff_mcp/data/muscle_map.json` (primary sets count 1.0,
secondary 0.5) and a muscle is `recovering` inside a base window (72 h
legs/back, 48 h chest/shoulders/arms/core, 36 h calves/forearms) plus 6 h per
credited set above 4 in its last session, up to +24 h. `ready` once that window
passes, `untrained` if not hit in 30 days. Treat it as a heuristic, not the
app's verdict.

## Why writing is possible

The Liftoff app speaks tRPC at `/api/trpc/<procedure>`. The export CLI only uses the
two read procedures (`post.getMyPosts`, `fitnessService.fetchUserPresetsWithFolders`).
The same router exposes mutations that the app itself uses:

- `fitnessService.createPreset`
- `fitnessService.editPreset`
- `fitnessService.deletePreset`
- `fitnessService.createExercise` / `fitnessService.deleteExercise`
- `schedule.getSchedule` / `schedule.editSchedule` (recurring weekday template)
- `workoutSchedule.get` / `addWorkout` / `moveWorkout` / `removeWorkout` /
  `updateWorkout` (concrete scheduled sessions)
- `workoutSchedule.addOneOff` (an ad-hoc workout with no saved routine)
- `workoutSchedule.startPlan` / `editPlan` / `deletePlan` (generated plan)
- `food.getFoodLogsByDate` / `getUserFoods` / `getMacroGoals` (diary, catalogue, goals)
- `food.logFoodItem` / `deleteFoodLog` / `createCustomFood` / `editMacroGoals`
- `post.create` (a completed workout, via `workout_log`; it stamps the post now)
- `post.remove` (exists, but no tool exposes deletion of a real workout)

`createExercise` needs `name`, `exerciseTypes`, `muscle`, `primaryMuscles[]`,
`secondaryMuscles[]`, `equipment[]`, `difficulty`, `instructions`, `imageURI`
and `avatarURI`. `equipment` is an enum of app codes (`MEDICINE_BALL`,
`CROSSOVER_CABLE`, `HANDLE_BANDS`, `OTHER`, ...), so `exercise_create` passes
the codes through unchanged. The returned user exercise carries the generated
id that routines need.

The required input shapes were derived from the API's own Zod validation errors
(see `scripts/discover.py`) and verified with a create → read → delete round trip.

Nutrition lives in the same router. The saved-food catalogue (`food.getUserFoods`)
stores macros **per 100 g/ml**, while `food.logFoodItem` stores the macros for the
serving actually eaten. `nutrition_log_food` does that scaling: `grams=150` or
`servings=2` against a saved food, or explicit macros for a manual entry. The diary
read (`food.getFoodLogsByDate`) takes a date and an IANA time zone, so `nutrition_day`
defaults to today in `LIFTOFF_TIME_ZONE` (Europe/London unless set).

## Auth

Log in once, from this repo — no separate CLI to install:

```sh
uv run liftoff-mcp-auth login     # email + password
uv run liftoff-mcp-auth apple     # Sign in with Apple identity token
uv run liftoff-mcp-auth refresh   # paste an existing refresh token
uv run liftoff-mcp-auth capture   # capture a token from the phone app (proxy)
uv run liftoff-mcp-auth status    # is a token stored?
uv run liftoff-mcp-auth logout
```

`uv run liftoff-mcp auth <command>` is the same thing.

Tokens live in `~/.config/liftoff-mcp/auth.json` (mode 600). The server refreshes
them when they expire and writes the rotated pair back. If you already have the
old `~/.config/liftoff-export/auth.json`, it is read as a fallback, so an
existing login keeps working.

**Apple Sign-In accounts** have no password, so they need one token captured
from the phone app. This repo does it for you:

```sh
brew install mitmproxy          # once; or: pipx install mitmproxy
uv run liftoff-mcp-auth capture
```

`capture` starts a local mitmproxy, prints the phone steps (Wi-Fi proxy, then
trust the certificate from `http://mitm.it`), waits for the Liftoff sign-in,
saves the token and stops. **Afterwards remove the Wi-Fi proxy and the
certificate from the phone.** While it runs the proxy can see other HTTPS
traffic on the phone, so use a trusted network and only for this one login.

If you already have a token (Proxyman, or a previous capture), pass it directly:

```sh
uv run liftoff-mcp-auth apple   --identity-token "$JWT"
uv run liftoff-mcp-auth refresh --refresh-token "$RT"
```

**Google Sign-In accounts** also have no password; `capture` works for them too,
or use `refresh` with a token you already have.

Environment overrides:

- `LIFTOFF_REFRESH_TOKEN` — headless refresh token (never persisted)
- `LIFTOFF_API_BASE` — override the version-pinned host if Liftoff retires it
- `LIFTOFF_TIME_ZONE` — diary day boundary (default `Europe/London`)

## Install

```sh
git clone https://github.com/mpvii/liftoff-mcp.git
cd liftoff-mcp
uv sync
```

Versions are tagged; see [Releases](https://github.com/mpvii/liftoff-mcp/releases).
To pin one, clone its tag:

```sh
git clone --branch v0.1.0 https://github.com/mpvii/liftoff-mcp.git
```

Register it with OpenCode (local stdio server). Replace `/path/to/liftoff-mcp`
with the directory you cloned into:

```json
{
  "mcp": {
    "servers": {
      "liftoff": {
        "type": "local",
        "command": ["/path/to/liftoff-mcp/.venv/bin/liftoff-mcp"],
        "environment": { "PATH": "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin" }
      }
    }
  }
}
```

You can also run it straight from the repo with `uv run liftoff-mcp`.

Then the tools appear as `liftoff_status`, `liftoff_routines_list`,
`liftoff_routine_create`, and so on.

## Example

> "Create a push routine: bench press 3×8 at 80 kg, incline dumbbell press 3×10 at
> 30 kg, dips 3×10 bodyweight."

The agent calls `routine_create` without `confirm`, gets a preview, then repeats the
call with `confirm=true`. The routine appears in the Liftoff app immediately.

> "Log 150 g of salmon for dinner and tell me what's left today."

`nutrition_foods` resolves the saved food, `nutrition_log_food` previews the scaled
macros, and the confirmed write shows up in `nutrition_day` beside the goal remainder.

For a superset, pass an optional non-empty `superset` string on each exercise in the
group (for example the same label on both); omit it or use `null` for a straight set.
`routine_show` returns each exercise's `superset` field.

> "Log today's Stack speed session as the Speed Training marker."

`liftoff-sync-stack` reads the latest session from `stack-system-mcp`, checks
whether a `Speed Training` workout already exists on that date, and only writes
when the session is from today. It is a preview unless `--confirm` is passed.

```sh
STACK_SYSTEM_MCP=/path/to/stack-system-mcp/.venv/bin/stack-system-mcp \
  uv run liftoff-sync-stack

uv run liftoff-sync-stack --confirm
```

Liftoff timestamps `post.create` itself, so a session from an earlier day is
reported as `stale` rather than written on the wrong date. Schedule the command
late in the day (for example, with launchd or cron) so the marker lands on the
session's own date.

## Development

```sh
uv run pytest          # unit tests, no network
uv run ruff check .
uv run liftoff-mcp     # stdio
uv run liftoff-mcp --transport streamable-http --port 8766
```

`scripts/discover.py` is the safe probe used to find procedure names and input
schemas: a GET to a mutation returns 405 (`METHOD_NOT_SUPPORTED`) rather than
executing it, and an invalid POST returns the Zod field list without side effects.

## Caveats

- Liftoff is unofficial and version-pinned. If calls fail with "server is
  deprecated", set `LIFTOFF_API_BASE` to the host the current app uses.
- `routine_update` replaces the whole routine; there is no partial edit procedure.
- Routine `superset` values are passed through as strings; `liftoff-mcp` does not
  reinterpret the grouping convention.
- `nutrition_foods` is your saved/recent food catalogue, not Liftoff's global food
  database. For anything else, pass explicit macros to `nutrition_log_food` or add
  it with `nutrition_create_food`.
- Nutrition writes go to the current time; the tool does not backdate entries.
- `workout_log` also goes to the current time. It cannot backdate a workout, so
  the Stack sync only writes a session from today and reports older ones as stale.
- Exercise names resolve against your own history and routines. A brand-new
  exercise that you have never logged is not in the catalogue — create it first
  with `exercise_create` (or it will fail to resolve).
- Writing to Liftoff changes your real account. Preview, then confirm.
