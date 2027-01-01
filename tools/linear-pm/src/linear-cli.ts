#!/usr/bin/env npx tsx
/**
 * Linear CLI for personal-assistant.
 *
 * Adapted from taylor1355/npc-simulation/tools/linear-pm with team-key
 * parameterization and dependency-relation authoring (link/unlink).
 *
 * Auth: LINEAR_API_KEY (required), LINEAR_TEAM_KEY (default "PA").
 */

import { IssueRelationType, LinearClient, Team } from "@linear/sdk";

const API_KEY = process.env.LINEAR_API_KEY;
if (!API_KEY) {
  console.error("Set LINEAR_API_KEY environment variable");
  process.exit(1);
}

const TEAM_KEY = (process.env.LINEAR_TEAM_KEY || "PA").toUpperCase();
const IDENTIFIER_RE = new RegExp(`^${TEAM_KEY}-(\\d+)$`, "i");

const client = new LinearClient({ apiKey: API_KEY });

// --- Team / state helpers ---

let _cachedTeam: Team | null = null;
async function getTeam(): Promise<Team> {
  if (_cachedTeam) return _cachedTeam;
  const teams = await client.teams();
  const match = teams.nodes.find((t) => t.key.toUpperCase() === TEAM_KEY);
  if (match) {
    _cachedTeam = match;
    return match;
  }
  if (teams.nodes.length === 0) {
    throw new Error("No teams found in this Linear workspace.");
  }
  const [only, ...others] = teams.nodes;
  if (only && others.length === 0) {
    _cachedTeam = only;
    return only;
  }
  const keys = teams.nodes.map((t) => t.key).join(", ");
  throw new Error(
    `Team with key "${TEAM_KEY}" not found. Available: ${keys}. ` +
      `Set LINEAR_TEAM_KEY in .env.`
  );
}

async function getStates(teamId: string): Promise<Record<string, string>> {
  const team = await client.team(teamId);
  const states = await team.states();
  const map: Record<string, string> = {};
  for (const s of states.nodes) map[s.name] = s.id;
  return map;
}

// Looked up within the team: another team in the workspace can have a project of
// the same name, and a lookup by name alone would read whichever comes first.
async function findTeamProject(name: string) {
  const team = await getTeam();
  const projects = await team.projects({ first: 50 });
  const project = projects.nodes.find((p) => p.name.toLowerCase() === name.toLowerCase());
  return { team, project, available: projects.nodes.map((p) => p.name) };
}

// issueSearch is broken in @linear/sdk v78 (double-encodes variables).
// Use team.issues() with filters instead.
async function findByIdentifier(identifier: string) {
  const id = identifier.toUpperCase();
  const match = id.match(IDENTIFIER_RE);
  if (!match) return null;
  const num = parseInt(match[1]!);
  const team = await getTeam();
  const issues = await team.issues({
    filter: { number: { eq: num } },
    first: 1,
  });
  return issues.nodes[0] || null;
}

async function searchByTitle(query: string) {
  const team = await getTeam();
  const issues = await team.issues({
    filter: { title: { containsIgnoreCase: query } },
    first: 20,
  });
  return issues.nodes;
}

interface ResolvedLabels {
  labelIds: string[];
  unknown: string[];
}

async function resolveLabels(names: string[]): Promise<ResolvedLabels> {
  const all = await client.issueLabels({ first: 200 });
  const byName = new Map(all.nodes.map((l) => [l.name.toLowerCase(), l.id]));
  const labelIds: string[] = [];
  const unknown: string[] = [];
  for (const name of names) {
    const id = byName.get(name.toLowerCase());
    if (id !== undefined) labelIds.push(id);
    else unknown.push(name);
  }
  return { labelIds, unknown };
}

const PRIORITY_NAMES: Record<string, number> = {
  none: 0,
  urgent: 1,
  high: 2,
  medium: 3,
  low: 4,
  "0": 0,
  "1": 1,
  "2": 2,
  "3": 3,
  "4": 4,
};
const PRIORITY_LABELS: Record<number, string> = {
  0: "None",
  1: "Urgent",
  2: "High",
  3: "Medium",
  4: "Low",
};
const PRIORITY_TAGS: Record<number, string> = {
  0: "---",
  1: "URG",
  2: "HI ",
  3: "MED",
  4: "LOW",
};

// --- Commands ---

async function whoami() {
  const me = await client.viewer;
  const team = await getTeam();
  const states = await team.states();
  const labels = await client.issueLabels({ first: 200 });
  console.log(`User:   ${me.name} <${me.email}>`);
  console.log(`Team:   ${team.name} (${team.key})`);
  console.log(`States: ${states.nodes.map((s) => s.name).join(", ")}`);
  const labelNames = labels.nodes.map((l) => l.name).sort();
  console.log(`Labels: ${labelNames.length > 0 ? labelNames.join(", ") : "(none yet)"}`);
}

async function status() {
  const team = await getTeam();
  const states = await team.states();
  const stateNames = ["In Progress", "Todo", "Blocked", "Backlog", "Triage"];

  for (const stateName of stateNames) {
    const state = states.nodes.find((s) => s.name === stateName);
    if (!state) continue;

    const issues = await client.issues({
      first: 50,
      filter: {
        team: { id: { eq: team.id } },
        state: { id: { eq: state.id } },
      },
    });

    const count = issues.nodes.length;
    if (count === 0 && !["In Progress", "Todo", "Blocked"].includes(stateName)) continue;

    console.log(`\n## ${stateName} (${count})`);
    for (const issue of issues.nodes.slice(0, 15)) {
      const project = await issue.project;
      const projStr = project ? ` [${project.name}]` : "";
      const tag = PRIORITY_TAGS[issue.priority] ?? "???";
      console.log(`  ${tag} ${issue.identifier}: ${issue.title}${projStr}`);
    }
    if (count > 15) console.log(`  ... and ${count - 15} more`);
  }
}

async function todo() {
  const team = await getTeam();
  const stateMap = await getStates(team.id);
  const todoStateId = stateMap["Todo"];
  if (!todoStateId) {
    console.error("Todo state not found in this team's workflow.");
    process.exit(1);
  }

  const issues = await client.issues({
    first: 50,
    filter: {
      team: { id: { eq: team.id } },
      state: { id: { eq: todoStateId } },
    },
  });

  issues.nodes.sort((a, b) => (a.priority || 5) - (b.priority || 5));

  console.log(`## Todo Issues (${issues.nodes.length})\n`);
  for (const issue of issues.nodes) {
    const labels = await issue.labels();
    const typeLabel = labels.nodes.find((l) =>
      [
        "feature",
        "bug",
        "tech-debt",
        "investigation",
        "docs",
        "life-task",
        "research",
        "vault-organization",
        "reading",
        "health",
        "relationship",
      ].includes(l.name.toLowerCase())
    );
    const project = await issue.project;
    const projStr = project ? ` [${project.name}]` : "";
    const prio = PRIORITY_LABELS[issue.priority] ?? "?";
    console.log(
      `- **${issue.identifier}** (${prio}${typeLabel ? ", " + typeLabel.name : ""}): ${issue.title}${projStr}`
    );
  }
}

async function projectInfo(projectName: string) {
  const { team, project, available } = await findTeamProject(projectName);
  if (!project) {
    console.error(`Project "${projectName}" not found in team ${TEAM_KEY}.`);
    if (available.length > 0) {
      console.log("Available:", available.join(", "));
    } else {
      console.log("(no projects in this team yet)");
    }
    return;
  }

  // A project can belong to several teams, and then holds issues of them all.
  const issues = await project.issues({
    first: 100,
    filter: { team: { id: { eq: team.id } } },
  });
  const byState: Record<string, any[]> = {};
  for (const issue of issues.nodes) {
    const state = await issue.state;
    const name = state?.name || "Unknown";
    if (!byState[name]) byState[name] = [];
    byState[name]!.push(issue);
  }

  console.log(`## ${project.name}\n`);
  console.log(`${project.description || ""}\n`);

  const total = issues.nodes.length;
  const done = (byState["Done"] || []).length;
  console.log(
    `Progress: ${done}/${total} (${total > 0 ? Math.round((done / total) * 100) : 0}%)\n`
  );

  for (const [state, stateIssues] of Object.entries(byState)) {
    if (state === "Done" || state === "Cancelled" || state === "Canceled") continue;
    console.log(`### ${state} (${stateIssues.length})`);
    for (const issue of stateIssues) {
      console.log(`  ${issue.identifier}: ${issue.title}`);
    }
  }
}

// One JSONL record from the `project-states` command (PA-102).
// Python mirror: agent/src/personal_assistant_agent/tools/linear_cli.py ::
// ProjectStateLine — the field names must stay in sync (the audit skill
// checks this boundary).
type ProjectStateLine = {
  identifier: string;
  title: string;
  state: string; // workflow-state display name, e.g. "In Progress"
  stateType: string; // workflow-state type: "completed" | "canceled" | "started" | ...
  updatedAt: string; // ISO-8601
};

async function projectStates(projectName: string) {
  // Machine-readable issue states for the memory substrate's completion
  // detection (PA-102): one JSON object per line, no grouping or filtering.
  const { team, project } = await findTeamProject(projectName);
  if (!project) {
    console.error(`Project "${projectName}" not found in team ${TEAM_KEY}.`);
    process.exitCode = 1;
    return;
  }
  // One GraphQL request per page with `state` selected inline. The SDK's
  // lazy `await issue.state` would cost one extra API call per issue (N+1:
  // up to 250 per project per refresh). Pages are walked to completion:
  // `first: 250` alone silently truncates larger projects, and a Done issue
  // falling out of the window would be re-reported as a completion when it
  // re-enters (the pagination half of PA-102's stale-done bug).
  const query = `
    query ProjectIssueStates($projectId: String!, $teamId: ID!, $after: String) {
      project(id: $projectId) {
        issues(
          first: 250
          after: $after
          orderBy: updatedAt
          filter: { team: { id: { eq: $teamId } } }
        ) {
          nodes {
            identifier
            title
            updatedAt
            state { name type }
          }
          pageInfo { hasNextPage endCursor }
        }
      }
    }`;
  type ProjectIssuesData = {
    project: {
      issues: {
        nodes: Array<{
          identifier: string;
          title: string;
          updatedAt: string;
          state: { name: string; type: string } | null;
        }>;
        pageInfo: { hasNextPage: boolean; endCursor: string };
      };
    };
  };
  type ProjectIssuesVars = { projectId: string; teamId: string; after?: string };
  let after: string | undefined = undefined;
  for (;;) {
    // The annotations here and on `conn` keep TypeScript from inferring `after`
    // from itself: each page's cursor feeds the next request.
    const vars: ProjectIssuesVars = { projectId: project.id, teamId: team.id };
    if (after !== undefined) vars.after = after;
    const res = await client.client.rawRequest<ProjectIssuesData, ProjectIssuesVars>(query, vars);
    if (res.errors?.length) {
      throw new Error(`projectStates query failed: ${JSON.stringify(res.errors)}`);
    }
    const conn: ProjectIssuesData["project"]["issues"] | undefined = res.data?.project?.issues;
    if (!conn) break;
    for (const n of conn.nodes) {
      const line: ProjectStateLine = {
        identifier: n.identifier,
        title: n.title,
        state: n.state?.name ?? "Unknown",
        stateType: n.state?.type ?? "unknown",
        updatedAt: n.updatedAt,
      };
      console.log(JSON.stringify(line));
    }
    if (!conn.pageInfo.hasNextPage) break;
    after = conn.pageInfo.endCursor;
  }
}

// --- Jobs for the PC (docs/PC_JOBS.md) ---

const JOBS_PROJECT = "PC jobs";

// One JSON object per line. Python mirror: pc_jobs/queue.py :: QueuedJob — the
// field names must stay in sync.
interface QueuedJobLine {
  identifier: string;
  title: string;
  createdAt: string;
  // "me" is the person whose key this is. A bot, or an issue that came in through
  // mail, Slack or GitHub, is never "me", even when Linear also names a creator.
  madeBy: "me" | "a bot" | "an integration" | "someone else";
}

async function queuedJobs() {
  const query = `
    query QueuedJobs($team: String!, $project: String!) {
      viewer { id }
      issues(
        first: 50
        orderBy: createdAt
        filter: {
          team: { key: { eq: $team } }
          project: { name: { eq: $project } }
          state: { type: { in: ["triage", "backlog", "unstarted"] } }
        }
      ) {
        nodes {
          identifier
          title
          createdAt
          integrationSourceType
          creator { id }
          botActor { id }
          externalUserCreator { id }
        }
      }
    }`;
  type QueuedJobsData = {
    viewer: { id: string };
    issues: {
      nodes: Array<{
        identifier: string;
        title: string;
        createdAt: string;
        integrationSourceType: string | null;
        creator: { id: string } | null;
        botActor: { id: string | null } | null;
        externalUserCreator: { id: string } | null;
      }>;
    };
  };
  const res = await client.client.rawRequest<
    QueuedJobsData,
    { team: string; project: string }
  >(query, { team: TEAM_KEY, project: JOBS_PROJECT });
  if (res.errors?.length || !res.data) {
    throw new Error(`queuedJobs query failed: ${JSON.stringify(res.errors)}`);
  }
  const me = res.data.viewer.id;
  for (const n of res.data.issues.nodes) {
    let madeBy: QueuedJobLine["madeBy"] = "me";
    if (n.botActor !== null) madeBy = "a bot";
    else if (n.integrationSourceType !== null) madeBy = "an integration";
    else if (n.externalUserCreator !== null || n.creator?.id !== me) madeBy = "someone else";
    const line: QueuedJobLine = {
      identifier: n.identifier,
      title: n.title,
      createdAt: n.createdAt,
      madeBy,
    };
    console.log(JSON.stringify(line));
  }
}

async function issueInfo(identifier: string) {
  const issue = await findByIdentifier(identifier);
  if (!issue) {
    console.error(`Issue ${identifier} not found`);
    return;
  }

  const state = await issue.state;
  const labels = await issue.labels();
  const project = await issue.project;
  const relations = await issue.relations();

  console.log(`## ${issue.identifier}: ${issue.title}\n`);
  console.log(`**State**: ${state?.name || "?"}`);
  console.log(`**Priority**: ${PRIORITY_LABELS[issue.priority] ?? "?"}`);
  console.log(`**Labels**: ${labels.nodes.map((l) => l.name).join(", ") || "(none)"}`);
  if (project) console.log(`**Project**: ${project.name}`);
  console.log(`**URL**: ${issue.url}`);

  const invRelations = await issue.inverseRelations();
  if (relations.nodes.length > 0 || invRelations.nodes.length > 0) {
    console.log(`\n### Relations`);
    for (const rel of relations.nodes) {
      const related = await rel.relatedIssue;
      if (related) {
        console.log(`  ${rel.type}: ${related.identifier} — ${related.title}`);
      }
    }
    for (const rel of invRelations.nodes) {
      const blocker = await rel.issue;
      if (blocker && rel.type === "blocks") {
        console.log(`  blocked by: ${blocker.identifier} — ${blocker.title}`);
      }
    }
  }

  console.log(`\n### Description\n`);
  console.log(issue.description || "(no description)");
}

async function search(query: string) {
  const results = await searchByTitle(query);
  console.log(`## Search: "${query}" (${results.length} results)\n`);
  for (const issue of results) {
    const state = await issue.state;
    console.log(`  ${issue.identifier} [${state?.name}]: ${issue.title}`);
  }
}

async function blocked() {
  const team = await getTeam();
  const stateMap = await getStates(team.id);
  const blockedId = stateMap["Blocked"];

  const blockedStateIssues = blockedId
    ? await client.issues({
        first: 50,
        filter: {
          team: { id: { eq: team.id } },
          state: { id: { eq: blockedId } },
        },
      })
    : { nodes: [] as any[] };

  const allIssues = await team.issues({ first: 250 });
  const blockedStateIssueIds = new Set(blockedStateIssues.nodes.map((i: any) => i.id));

  const allBlocked: Array<{ issue: any; blockers: string[] }> = [];

  for (const issue of allIssues.nodes) {
    const invRels = await issue.inverseRelations();
    const blockers: string[] = [];
    for (const rel of invRels.nodes) {
      if (rel.type === "blocks") {
        const blocker = await rel.issue;
        if (blocker) blockers.push(blocker.identifier);
      }
    }
    const issueState = await issue.state;
    const stateName = issueState?.name || "";
    if (stateName === "Done" || stateName === "Cancelled" || stateName === "Canceled") continue;

    if (blockers.length > 0 || blockedStateIssueIds.has(issue.id)) {
      allBlocked.push({ issue, blockers });
    }
  }

  console.log(`## Blocked Issues (${allBlocked.length})\n`);
  for (const { issue, blockers } of allBlocked) {
    const blockerStr =
      blockers.length > 0 ? ` (blocked by: ${blockers.join(", ")})` : " (manually blocked)";
    console.log(`  ${issue.identifier}: ${issue.title}${blockerStr}`);
  }
}

async function next() {
  const team = await getTeam();
  const stateMap = await getStates(team.id);
  if (!stateMap["Todo"]) {
    console.log("No Todo state in this team's workflow.");
    return;
  }

  const todoIssues = await client.issues({
    first: 50,
    filter: {
      team: { id: { eq: team.id } },
      state: { id: { eq: stateMap["Todo"] } },
    },
  });

  if (todoIssues.nodes.length === 0) {
    console.log("No Todo issues. Check Backlog for items to promote.");
    return;
  }

  // Sort by priority client-side and skip blocked.
  todoIssues.nodes.sort((a, b) => (a.priority || 5) - (b.priority || 5));
  const candidates = [];
  for (const issue of todoIssues.nodes) {
    const invRels = await issue.inverseRelations();
    const isBlocked = invRels.nodes.some((r) => r.type === "blocks");
    if (!isBlocked) candidates.push(issue);
  }

  console.log("## Suggested Next Issues\n");
  console.log("Top candidates from Todo, ordered by priority, blockers excluded:\n");

  for (const issue of candidates.slice(0, 5)) {
    const labels = await issue.labels();
    const project = await issue.project;
    const labelStr = labels.nodes.map((l) => l.name).join(", ");
    const projStr = project ? ` [${project.name}]` : "";
    const prio = PRIORITY_LABELS[issue.priority] ?? "?";
    console.log(`**${issue.identifier}** (${prio}): ${issue.title}${projStr}`);
    if (labelStr) console.log(`  Labels: ${labelStr}`);
    console.log(`  URL: ${issue.url}\n`);
  }
}

async function setState(args: string[]) {
  const stateWords: string[] = [];
  const identifiers: string[] = [];
  for (const arg of args) {
    if (IDENTIFIER_RE.test(arg)) {
      identifiers.push(arg);
    } else if (identifiers.length === 0) {
      stateWords.push(arg);
    } else {
      console.error(
        `Unexpected argument "${arg}" after issue IDs. Usage: set-state <State Name> <id> [id...]`
      );
      process.exit(1);
    }
  }

  const stateName = stateWords.join(" ");
  if (!stateName || identifiers.length === 0) {
    console.error(`Usage: set-state <State Name> <${TEAM_KEY}-XX> [${TEAM_KEY}-YY ...]`);
    process.exit(1);
  }

  const team = await getTeam();
  const stateMap = await getStates(team.id);
  const stateId = stateMap[stateName];
  if (!stateId) {
    console.error(
      `State "${stateName}" not found. Available: ${Object.keys(stateMap).join(", ")}`
    );
    process.exit(1);
  }

  let failed = false;
  for (const id of identifiers) {
    const issue = await findByIdentifier(id);
    if (!issue) {
      console.error(`Issue ${id} not found`);
      failed = true;
      continue;
    }
    await client.updateIssue(issue.id, { stateId });
    console.log(`${issue.identifier} → ${stateName}`);
  }
  if (failed) process.exit(1);
}

async function setPriority(args: string[]) {
  if (args.length < 2) {
    console.error(
      `Usage: set-priority <priority> <${TEAM_KEY}-XX> [${TEAM_KEY}-YY ...]`
    );
    console.error("Priority: 0=None, 1=Urgent, 2=High, 3=Medium, 4=Low");
    process.exit(1);
  }

  const priority = PRIORITY_NAMES[args[0]!.toLowerCase()];
  if (priority === undefined) {
    console.error(
      `Unknown priority "${args[0]}". Use: None, Urgent, High, Medium, Low (or 0-4)`
    );
    process.exit(1);
  }

  const identifiers = args.slice(1);
  let failed = false;
  for (const id of identifiers) {
    const issue = await findByIdentifier(id);
    if (!issue) {
      console.error(`Issue ${id} not found`);
      failed = true;
      continue;
    }
    await client.updateIssue(issue.id, { priority });
    console.log(`${issue.identifier} priority → ${PRIORITY_LABELS[priority]}`);
  }
  if (failed) process.exit(1);
}

// --- Life tasks ---

// Fixed here and not an argument: an assistant that could name a project could put
// an issue in any of them, also in one that something else acts on.
const LIFE_TASKS_PROJECT = "Personal";
// The steps of the team's estimate scale that pa_mcp offers.
const ESTIMATES = [1, 2, 3, 5, 8];
const DATE_RE = /^\d{4}-\d{2}-\d{2}$/;

// Python mirror: agent/src/personal_assistant_agent/tools/linear_cli.py ::
// LinearClient.create_life_task
interface LifeTaskInput {
  title: string;
  description?: string;
  priority?: number;
  labels?: string[];
  state?: string;
  dueDate?: string;
  estimate?: number;
  parent?: string;
}

function isRealDate(text: string): boolean {
  if (!DATE_RE.test(text)) return false;
  const parsed = new Date(`${text}T00:00:00Z`);
  // JavaScript reads February 30 as March 2.
  return !Number.isNaN(parsed.getTime()) && parsed.toISOString().startsWith(text);
}

async function createLifeTask() {
  let input = "";
  for await (const chunk of process.stdin) input += chunk;
  const data: LifeTaskInput = JSON.parse(input);

  const refuse = (why: string): never => {
    console.error(`${why} Nothing was created.`);
    process.exit(1);
  };

  if (!data.title) refuse("A life task needs a title.");
  if (data.dueDate !== undefined && !isRealDate(data.dueDate)) {
    refuse(`"${data.dueDate}" is not a date like 2027-01-31.`);
  }
  if (data.estimate !== undefined && !ESTIMATES.includes(data.estimate)) {
    refuse(`${data.estimate} is not an estimate. Use one of ${ESTIMATES.join(", ")}.`);
  }

  const { team, project } = await findTeamProject(LIFE_TASKS_PROJECT);
  if (!project) return refuse(`Team ${TEAM_KEY} has no "${LIFE_TASKS_PROJECT}" project.`);

  let parentId: string | undefined;
  if (data.parent !== undefined) {
    const parent = await findByIdentifier(data.parent);
    if (!parent) return refuse(`Parent ${data.parent} not found.`);
    const parentProject = await parent.project;
    if (parentProject?.id !== project.id) {
      refuse(`Parent ${parent.identifier} is not in the "${project.name}" project.`);
    }
    parentId = parent.id;
  }

  const stateMap = await getStates(team.id);
  const stateName = data.state || "Todo";
  const stateId = stateMap[stateName];
  if (!stateId) {
    return refuse(`Unknown state "${stateName}". Use: ${Object.keys(stateMap).join(", ")}.`);
  }

  const { labelIds, unknown } = await resolveLabels(data.labels || []);
  const result = await client.createIssue({
    teamId: team.id,
    projectId: project.id,
    title: data.title,
    description: data.description || "",
    priority: data.priority ?? 0,
    labelIds,
    stateId,
    ...(data.dueDate !== undefined ? { dueDate: data.dueDate } : {}),
    ...(data.estimate !== undefined ? { estimate: data.estimate } : {}),
    ...(parentId !== undefined ? { parentId } : {}),
  });

  const issue = await result.issue;
  if (!issue) return refuse("Linear returned no issue.");
  console.log(`Created ${issue.identifier}: ${issue.title}`);
  console.log(`URL: ${issue.url}`);
  if (unknown.length > 0) {
    console.log(`Warning: created without unknown label(s): ${unknown.join(", ")}`);
  }
}

async function createIssue(args: string[]) {
  let data: {
    title: string;
    description?: string;
    priority?: number;
    labels?: string[];
    state?: string;
  };

  if (args.length > 0 && !args[0]!.startsWith("--")) {
    const title = args[0]!;
    const flags: Record<string, string[]> = {};
    let i = 1;
    while (i < args.length) {
      if (args[i]!.startsWith("--")) {
        const key = args[i]!.slice(2);
        const values: string[] = [];
        i++;
        while (i < args.length && !args[i]!.startsWith("--")) {
          values.push(args[i]!);
          i++;
        }
        flags[key] = (flags[key] || []).concat(values);
      } else {
        i++;
      }
    }

    const priorityArg = (flags.priority || [])[0]?.toLowerCase();
    const description = (flags.description || []).join(" ") || undefined;
    const priority = priorityArg ? PRIORITY_NAMES[priorityArg] : undefined;
    const labels = flags.label || undefined;
    const state = (flags.state || [])[0] || undefined;
    // Omit keys whose value is undefined rather than assigning `undefined`,
    // so the object satisfies the exactOptionalPropertyTypes target type.
    data = {
      title,
      ...(description !== undefined ? { description } : {}),
      ...(priority !== undefined ? { priority } : {}),
      ...(labels !== undefined ? { labels } : {}),
      ...(state !== undefined ? { state } : {}),
    };
  } else {
    let input = "";
    for await (const chunk of process.stdin) input += chunk;
    data = JSON.parse(input);
  }

  if (!data.title) {
    console.error('Usage: create "Title" [--priority P] [--label L ...] [--description "D"] [--state S]');
    console.error("Or pipe JSON: echo '{\"title\":\"...\"}' | linear create");
    process.exit(1);
  }

  const team = await getTeam();
  const stateMap = await getStates(team.id);

  const { labelIds, unknown } = await resolveLabels(data.labels || []);

  const stateId = stateMap[data.state || "Triage"] || stateMap["Backlog"];
  const result = await client.createIssue({
    teamId: team.id,
    title: data.title,
    description: data.description || "",
    priority: data.priority || 0,
    labelIds,
    // Omit stateId when neither the requested state nor the Backlog fallback
    // resolves, matching the prior behavior of passing `undefined`.
    ...(stateId !== undefined ? { stateId } : {}),
  });

  const issue = await result.issue;
  if (issue) {
    console.log(`Created ${issue.identifier}: ${issue.title}`);
    console.log(`URL: ${issue.url}`);
    // Losing a capture over a misspelt label would be worse than creating it
    // without one, so say what was dropped. On stdout, because that is the only
    // stream LinearClient hands back to the agent.
    if (unknown.length > 0) {
      console.log(`Warning: created without unknown label(s): ${unknown.join(", ")}`);
    }
    if (data.state && !stateMap[data.state]) {
      const fallback = stateMap["Backlog"] ? "Backlog" : "the team's default state";
      console.log(`Warning: unknown state "${data.state}"; created in ${fallback}`);
    }
  }
}

async function updateIssue() {
  let input = "";
  for await (const chunk of process.stdin) input += chunk;

  const data = JSON.parse(input);
  if (!data.identifier) {
    console.error(`JSON must include 'identifier' (e.g., ${TEAM_KEY}-1)`);
    process.exit(1);
  }

  const issue = await findByIdentifier(data.identifier);
  if (!issue) {
    console.error(`Issue ${data.identifier} not found`);
    process.exit(1);
  }

  const updatePayload: Record<string, any> = {};

  if (data.title) updatePayload.title = data.title;
  if (data.description !== undefined) updatePayload.description = data.description;

  if (data.priority !== undefined) {
    const p =
      typeof data.priority === "string"
        ? PRIORITY_NAMES[data.priority.toLowerCase()]
        : data.priority;
    if (p === undefined) {
      console.error(`Unknown priority "${data.priority}". Use: None, Urgent, High, Medium, Low (or 0-4)`);
      console.error(`Nothing written to ${issue.identifier}.`);
      process.exit(1);
    }
    updatePayload.priority = p;
  }

  if (data.state) {
    const team = await getTeam();
    const stateMap = await getStates(team.id);
    const stateId = stateMap[data.state];
    if (!stateId) {
      console.error(`Unknown state "${data.state}". Use: ${Object.keys(stateMap).join(", ")}`);
      console.error(`Nothing written to ${issue.identifier}.`);
      process.exit(1);
    }
    updatePayload.stateId = stateId;
  }

  if (data.labels) {
    const { labelIds, unknown } = await resolveLabels(data.labels as string[]);
    // `labelIds` replaces the issue's whole label set, so writing only the names
    // that resolved would strip labels the caller meant to keep.
    if (unknown.length > 0) {
      console.error(`Unknown label(s): ${unknown.join(", ")}`);
      console.error(`Nothing written to ${issue.identifier}: 'labels' replaces the whole set.`);
      process.exit(1);
    }
    if (labelIds.length > 0) updatePayload.labelIds = labelIds;
  }

  if (Object.keys(updatePayload).length === 0) {
    console.log("No fields to update");
    return;
  }

  await client.updateIssue(issue.id, updatePayload);
  console.log(`Updated ${issue.identifier}: ${data.title || issue.title}`);
  console.log(`URL: ${issue.url}`);
}

async function comment(args: string[]) {
  if (args.length < 2) {
    console.error(`Usage: comment <${TEAM_KEY}-XX> <body...>  (use - to read body from stdin)`);
    process.exit(1);
  }
  const identifier = args[0]!;
  let body = args.slice(1).join(" ");
  if (body === "-") {
    let input = "";
    for await (const chunk of process.stdin) input += chunk;
    body = input.replace(/\s+$/, "");
  }
  if (!body) {
    console.error("Empty comment body");
    process.exit(1);
  }

  const issue = await findByIdentifier(identifier);
  if (!issue) {
    console.error(`Issue ${identifier} not found`);
    process.exit(1);
  }

  const result = await client.createComment({ issueId: issue.id, body });
  if (result.success) {
    console.log(`Comment added to ${issue.identifier}`);
  } else {
    console.error("Failed to add comment");
    process.exit(1);
  }
}

async function link(args: string[]) {
  if (args.length < 2) {
    console.error(
      `Usage: link <blocker-id> <blocked-id>\n` +
        `  e.g. link ${TEAM_KEY}-5 ${TEAM_KEY}-12  (means: ${TEAM_KEY}-5 blocks ${TEAM_KEY}-12)`
    );
    process.exit(1);
  }
  const blocker = await findByIdentifier(args[0]!);
  const blocked = await findByIdentifier(args[1]!);
  if (!blocker) {
    console.error(`Issue ${args[0]} not found`);
    process.exit(1);
  }
  if (!blocked) {
    console.error(`Issue ${args[1]} not found`);
    process.exit(1);
  }

  const result = await client.createIssueRelation({
    issueId: blocker.id,
    relatedIssueId: blocked.id,
    type: IssueRelationType.Blocks,
  });
  if (result.success) {
    console.log(`${blocker.identifier} now blocks ${blocked.identifier}`);
  } else {
    console.error("Failed to create relation");
    process.exit(1);
  }
}

async function unlink(args: string[]) {
  if (args.length < 2) {
    console.error(`Usage: unlink <blocker-id> <blocked-id>`);
    process.exit(1);
  }
  const blocker = await findByIdentifier(args[0]!);
  const blocked = await findByIdentifier(args[1]!);
  if (!blocker || !blocked) {
    console.error(`Issue not found: ${!blocker ? args[0] : args[1]}`);
    process.exit(1);
  }

  const relations = await blocker.relations();
  let relationId: string | null = null;
  for (const rel of relations.nodes) {
    if (rel.type !== "blocks") continue;
    const related = await rel.relatedIssue;
    if (related && related.id === blocked.id) {
      relationId = rel.id;
      break;
    }
  }

  if (!relationId) {
    console.error(`No 'blocks' relation found from ${blocker.identifier} to ${blocked.identifier}`);
    process.exit(1);
  }

  const result = await client.deleteIssueRelation(relationId);
  if (result.success) {
    console.log(`Unlinked: ${blocker.identifier} no longer blocks ${blocked.identifier}`);
  } else {
    console.error("Failed to delete relation");
    process.exit(1);
  }
}

// --- Setup ---

interface LabelSpec {
  name: string;
  description: string;
  color: string;
  group: "type" | "strategic" | "subsystem" | "context";
}

// Personal-assistant label taxonomy. See docs/LINEAR_CONVENTIONS.md.
// Order matters: keep groups together for easier review in Linear UI.
const LABELS: LabelSpec[] = [
  // Type — exactly one per issue.
  { name: "feature", description: "New capability", color: "#10b981", group: "type" },
  { name: "bug", description: "Something broken", color: "#ef4444", group: "type" },
  { name: "tech-debt", description: "Cleanup, refactor, deferred fix", color: "#92400e", group: "type" },
  { name: "investigation", description: "Open question that needs research before action", color: "#eab308", group: "type" },
  { name: "docs", description: "Documentation work", color: "#3b82f6", group: "type" },
  { name: "life-task", description: "Real-world task (errand, appointment, contact)", color: "#6366f1", group: "type" },
  { name: "research", description: "Multi-step research deliverable, deep work", color: "#a855f7", group: "type" },
  { name: "vault-organization", description: "Vault frontmatter, Bases views, MOCs, restructuring", color: "#ec4899", group: "type" },
  { name: "reading", description: "Books, articles, courses to digest", color: "#f97316", group: "type" },
  { name: "health", description: "Habits, fitness, medical", color: "#14b8a6", group: "type" },
  { name: "relationship", description: "People-related (call, plan for, send)", color: "#fb7185" , group: "type" },
  // Strategic — optional, can stack.
  { name: "urgent", description: "Time-pressing; bumps tier-1 priority", color: "#dc2626", group: "strategic" },
  { name: "quick-win", description: "<30 min; agent fits into spare cycles", color: "#84cc16", group: "strategic" },
  { name: "keystone", description: "Unblocks ≥3 other issues", color: "#8b5cf6", group: "strategic" },
  { name: "experiment", description: "Try-it-and-see; OK to abandon", color: "#0ea5e9", group: "strategic" },
  { name: "ongoing", description: "Recurring; doesn't fully complete", color: "#6b7280", group: "strategic" },
  // Track — discriminates work-on-the-system from work-the-system-does.
  { name: "track-build", description: "Building the assistant (dev work, agent itself)", color: "#0891b2", group: "strategic" },
  { name: "track-use", description: "Using the assistant (operational work it does for the user)", color: "#65a30d", group: "strategic" },
  // Context — where a life-task gets done.
  { name: "@call", description: "Needs a phone call", color: "#a855f7", group: "context" },
  { name: "@online", description: "Done at a computer or phone", color: "#a855f7", group: "context" },
  { name: "@home", description: "Done at home", color: "#a855f7", group: "context" },
  { name: "@errand", description: "Done while out", color: "#a855f7", group: "context" },
  { name: "@deep-work", description: "Needs a long quiet stretch", color: "#a855f7", group: "context" },
  { name: "@anywhere", description: "Done anywhere", color: "#a855f7", group: "context" },
  { name: "waiting-for", description: "Someone else has the next move", color: "#a855f7", group: "context" },
  // Subsystem — for dev-typed issues against this repo.
  { name: "agent", description: "agent/ — Python NeMo-based core", color: "#475569", group: "subsystem" },
  { name: "executor", description: "executor/ — Go service applying proposals", color: "#475569", group: "subsystem" },
  { name: "sync", description: "sync/ — vault two-way sync", color: "#475569", group: "subsystem" },
  { name: "dispatcher", description: "dispatcher/ — debounced trigger batcher", color: "#475569", group: "subsystem" },
  { name: "sms", description: "sms/ — Twilio bridge", color: "#475569", group: "subsystem" },
  { name: "devops", description: "devops/ — v2 PR submission service", color: "#475569", group: "subsystem" },
  { name: "linear-tool", description: "tools/linear + tools/linear-pm/", color: "#475569", group: "subsystem" },
  { name: "infra", description: "compose, docker, CI, repo-level config", color: "#475569", group: "subsystem" },
];

async function setupLabels() {
  const team = await getTeam();
  // Filter to team-scoped + workspace-scoped labels (workspace ones still
  // count for "exists" purposes — Linear lets you reference them).
  const existing = await client.issueLabels({
    first: 250,
    filter: { team: { id: { eq: team.id } } },
  });
  const existingByName = new Set(existing.nodes.map((l) => l.name.toLowerCase()));

  // Also inspect workspace-scoped labels (no team filter) so we don't
  // create a team duplicate of a workspace-scoped one.
  const workspace = await client.issueLabels({ first: 250 });
  const workspaceByName = new Map<string, string>();
  for (const l of workspace.nodes) {
    if (!l.team) workspaceByName.set(l.name.toLowerCase(), l.id);
  }

  let created = 0;
  let skipped = 0;
  let workspaceConflict = 0;
  for (const spec of LABELS) {
    const lower = spec.name.toLowerCase();
    if (existingByName.has(lower)) {
      skipped++;
      continue;
    }
    if (workspaceByName.has(lower)) {
      // A workspace-scoped label with this name already exists. Don't
      // shadow it with a team-scoped one — note and skip.
      console.log(`  ~ ${spec.name}: workspace-scoped label already exists, skipping`);
      workspaceConflict++;
      continue;
    }
    const result = await client.createIssueLabel({
      teamId: team.id,
      name: spec.name,
      description: spec.description,
      color: spec.color,
    });
    if (result.success) {
      console.log(`  + ${spec.name} (${spec.group})`);
      created++;
    } else {
      console.error(`  ! ${spec.name}: failed to create`);
    }
  }
  console.log(
    `\nLabels: ${created} created, ${skipped} already present, ${workspaceConflict} workspace-conflicts (idempotent — re-run safe)`
  );
}

// --- Main ---

const [, , command, ...args] = process.argv;

async function main() {
  switch (command) {
    case "whoami":
      await whoami();
      break;
    case "status":
      await status();
      break;
    case "todo":
      await todo();
      break;
    case "project":
      await projectInfo(args.join(" "));
      break;
    case "project-states":
      await projectStates(args.join(" "));
      break;
    case "queued-jobs":
      await queuedJobs();
      break;
    case "issue":
      await issueInfo(args[0]!);
      break;
    case "pickup":
      await setState(["In Progress", ...args]);
      break;
    case "done":
      await setState(["Done", ...args]);
      break;
    case "search":
      await search(args.join(" "));
      break;
    case "blocked":
      await blocked();
      break;
    case "next":
      await next();
      break;
    case "create":
      await createIssue(args);
      break;
    case "create-life-task":
      await createLifeTask();
      break;
    case "update":
      await updateIssue();
      break;
    case "set-state":
      await setState(args);
      break;
    case "set-priority":
      await setPriority(args);
      break;
    case "comment":
      await comment(args);
      break;
    case "link":
      await link(args);
      break;
    case "unlink":
      await unlink(args);
      break;
    case "setup-labels":
      await setupLabels();
      break;
    default:
      console.log(
        `Usage: linear <command> [args]\n` +
          `\n` +
          `Read:    whoami | status | todo | project <name> | issue <id> |\n` +
          `         search <query> | blocked | next\n` +
          `Write:   pickup <id> [id...] | done <id> [id...] |\n` +
          `         set-state <State Name> <id> [id...] |\n` +
          `         set-priority <priority> <id> [id...] |\n` +
          `         create "Title" [--priority P] [--label L ...] [--description D] [--state S] |\n` +
          `         create-life-task  (json on stdin: {title, description?, priority?, labels?, state?,\n` +
          `                 dueDate?, estimate?, parent?}; always in the "${LIFE_TASKS_PROJECT}" project) |\n` +
          `         update  (json on stdin: {identifier, title?, description?, priority?, state?, labels?}) |\n` +
          `         comment <id> <body|->  (- reads from stdin) |\n` +
          `         link <blocker> <blocked> | unlink <blocker> <blocked>\n` +
          `Setup:   setup-labels  (idempotent: creates personal-assistant taxonomy)`
      );
  }
}

main().catch((err) => {
  console.error(`Error: ${err.message || err}`);
  process.exit(1);
});
