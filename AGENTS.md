# AGENTS.md — liftoff-mcp

An MCP server over the Liftoff (gymbros.com) tRPC API. It reads *and writes*
your routines. The upstream `liftoff-export` CLI is export-only; this project
adds the mutations the iOS/Android app uses.

## Rules

1. **Kilograms at the boundary.** Tools take and return kg. Liftoff stores
   pounds; `units.py` converts. `weight_lb` is reference only — never report it
   as a kilogram figure.
2. **Writes are gated.** Every write tool — routines, exercises, schedule,
   plan, nutrition and completed workouts — returns a preview and writes
   nothing unless `confirm=true`. Keep it that way. A test must never call a
   write with `confirm=true`.
3. **No secrets in the repo.** Tokens live in
   `~/.config/liftoff-mcp/auth.json`, minted by `liftoff-mcp-auth` (or
   `liftoff-mcp auth`). The old `~/.config/liftoff-export/auth.json` is read as
   a fallback. The server refreshes and rewrites them; never copy them into a
   file here or into logs.
4. **Exercise ids come from real data.** There is no catalogue procedure.
   `Catalog.from_api` builds the list from logged workouts, saved routines and
   the user's custom exercises. Do not invent ids.
5. **`editPreset` is a full replacement.** There is no partial update procedure.
   `routine_update` requires the complete exercise list; `routine_show` first.

## Calendar mirroring

The user keeps their training schedule in Apple Calendar's **Home** calendar.
When a tool writes a concrete dated workout (`schedule_add_workout`,
`schedule_add_one_off`, `schedule_move_workout`, `plan_start`), mirror it:

- **Calendar:** Home (the personal iCloud calendar, not Family or Work).
- **Time:** 18:00–19:00 Europe/London unless the user says otherwise.
- **Title:** `Gym — <workout name>`.
- **Notes:** `Liftoff scheduled workout: <workout name>.`
- **Mondays:** the recurring `Gym — Full Body A (Upper + Speed)` series at
  18:00 is the standing Monday block. Do not create a second Monday event;
  rename the series if the Monday routine changes.
- Check the date first and skip if an equivalent event already exists.
- When a scheduled workout is moved or removed, move or remove its calendar
  event too.

The Apple Calendar MCP writes immediately, so confirm the calendar and time
once, then keep the schedule in sync without asking again.

## Layout

```
src/liftoff_mcp/api.py       tRPC transport + token refresh
src/liftoff_mcp/auth.py      liftoff-mcp-auth: login, token storage, proxy capture
src/liftoff_mcp/units.py     kg <-> lb, exercise-type codes, cuids
src/liftoff_mcp/catalog.py   name -> exercise id resolution
src/liftoff_mcp/exercises.py custom-exercise payload + validation
src/liftoff_mcp/routines.py  preset build/decode + write flows
src/liftoff_mcp/schedule.py  weekly template + concrete scheduled workouts + plan
src/liftoff_mcp/nutrition.py food diary, saved-food catalogue, macro goals
src/liftoff_mcp/completed.py completed-workout payload via post.create
src/liftoff_mcp/workouts.py  read-only workout and bodyweight views
src/liftoff_mcp/recovery.py  derived per-muscle recovery estimate + bodygraph image link
src/liftoff_mcp/stack_sync.py one-way Stack session -> completed marker
src/liftoff_mcp/server.py    MCPServer tools (stdio by default)
scripts/discover.py          safe 405/Zod probe for new procedures
```

## Verified API surface

Queries: `post.getMyPosts`, `fitnessService.fetchUserPresetsWithFolders`,
`fitnessService.fetchUserExercises`, `user.refreshToken`, `schedule.getSchedule`,
`workoutSchedule.get`.

There is no catalogue procedure and **no recovery/soreness procedure** (a
4,000-name probe of `fitnessService.*`/`post.*`/`user.*`/`recovery.*` etc. found
none), and no exercise muscle API beyond `fetchUserExercises` for custom
exercises. `muscle_status` is therefore derived locally — see `recovery.py`.

Auth: `user.signIn` is a mutation taking
`{provider, ...}` where `provider` is `gymbros` (`usernameOrEmail` + `password`),
`apple` (`appleIdentityToken`, an Apple-issued JWT), `google` or `web`. It
returns `{accessToken, refreshToken, accessTokenExpiresAt}`. There is no web
login and no password-reset procedure, so Apple/Google accounts authenticate
with a token captured once from the mobile app (`liftoff-mcp-auth apple` /
`refresh`). `liftoff-mcp-auth capture` runs `mitmdump` locally, captures the
app's `user.signIn` response and stores the refresh token; it needs mitmproxy
on `PATH` (`brew install mitmproxy`) and the phone configured to proxy through
this Mac for one login.

Mutations: `fitnessService.createPreset`, `fitnessService.editPreset`,
`fitnessService.deletePreset`, `fitnessService.createExercise`,
`fitnessService.deleteExercise`, `schedule.editSchedule`,
`workoutSchedule.addWorkout` / `moveWorkout` / `removeWorkout` /
`updateWorkout` / `addOneOff` / `startPlan` / `editPlan` / `deletePlan`. `post.create` is
wired to `workout_log` and the Stack sync; `post.remove` exists but no tool exposes
deleting a real workout.

`post.create` needs `content`, `sessionDuration`, `sessionNotes`, `public`, `tags`,
`timeZone` and `exerciseData[]`; an exercise needs `exerciseIndex`, `exerciseName`,
`exerciseId`, `exerciseTypes` and `setsData[]`; a set needs `setIndex`, `setType`,
`inputOne` and `inputTwo`. It timestamps `startedAt`/`postedAt` itself — there is no
date field in the schema — so a post cannot be backdated. `post.remove` also needs
`wasPostedToday` and a full `workoutGenInput` (`equipment[]`, `duration`, `complexity`,
`userSex`, `typeOfWorkout`); it was used only for the disposable create -> read ->
delete verification. A `No Data` marker uses one set with `inputOne: 0` and
`inputTwo: 900` (seconds).

The schedule API is on hosts from app 2.18.x; the default base is
`https://v2-18-5.api.getgymbros.com`. `workoutSchedule.get` takes
`{unit, from, to}` with `yyyy-MM-dd` dates. `addWorkout` takes
`{userPresetId, date}`. The recurring template (`schedule.editSchedule`) takes
`{timeZone, scheduleData:[{dayIndex, dayType, reminderOffsetMinutes,
metadata?}]}`, where `dayType` is `USER_PRESET` / `REST` / `GENERATED_WORKOUT`
and a preset day carries `metadata:{userPresetId}`. `dayIndex` is 0-6 with
0 = Sunday. The endpoint upserts rather than replacing, and the client reads the
latest entry per weekday. `startPlan` needs goal/style/day/equipment enums plus
`workoutDuration` in seconds (minimum 600) and `workoutSplit: null`.

`addOneOff` is the ad-hoc path: `{date, workoutName, workout}` where `workout`
has `titleTags[]`, `exercises[]` (`exerciseId`, `sets[]`), `equipment[]`,
`complexity`, `duration` (minutes), `typeOfWorkout` and `generatedAt`. It does
not touch the routine list. `generatedAt` is a superjson Date, so the request
must carry `meta.values["workout.generatedAt"] = ["Date"]`; `LiftoffAPI.mutate`
accepts `meta_values` for this. A `ONE_OFF` scheduled row has `type: ONE_OFF`,
`userPresetId: null` and the workout inlined in `workout`.

Nutrition is the `food.*` router: `food.getUserFoods` (saved catalogue),
`food.getFoodLogsByDate` (`{date, timeZone}`, with `date` a full ISO datetime),
`food.getMacroGoals`, `food.logFoodItem`, `food.deleteFoodLog`,
`food.createCustomFood`, `food.deleteCustomFood`, `food.unsaveFood` and
`food.editMacroGoals`. Catalogue macros are **per 100 g/ml**; `logFoodItem`
expects the macros for the serving actually eaten, so scale by
`grams / 100`. `logFoodItem` sets `loggedAt` itself; the diary read groups by
the `date` and `timeZone` passed to it. `createCustomFood` also requires a
`mealType` and returns `{food, foodLog}`; `deleteCustomFood` removes a custom
food, while `unsaveFood` removes a bookmarked one and `saveFood` bookmarks.

`deletePreset` takes a bare string id but returns `{preset}`; `deleteExercise`
takes a bare string id and returns that id as a bare string. `createPreset`
needs `id`, `name`, `isPublic`, `exerciseData[]`; each exercise needs
`exerciseIndex`, `exerciseName`, `exerciseId`, `exerciseTypes`, `superset`,
`exerciseCuid`, `marketExerciseCuid`, `setsData[]`; each set needs `setIndex`,
`setType`, `inputOne`, `inputTwo`. `superset` is a nullable string; routine
tools accept an optional non-empty string on each exercise, strip it, pass it
through unchanged, and return it from `routine_show` (omit/null = straight
set). The server assigns the real preset id, so read it from the response.

`createExercise` needs `name`, `exerciseTypes`, `muscle`, `primaryMuscles[]`,
`secondaryMuscles[]`, `equipment[]`, `difficulty`, `instructions`, `imageURI`,
`avatarURI`. `equipment` is an enum (`MEDICINE_BALL`, `CROSSOVER_CABLE`,
`HANDLE_BANDS`, `OTHER`, ...); an empty array is valid for bodyweight work.
The returned object's `id` is the id routines must reference.

## Development

```sh
uv sync
uv run pytest
uv run ruff check .
uv run liftoff-mcp            # stdio
```
