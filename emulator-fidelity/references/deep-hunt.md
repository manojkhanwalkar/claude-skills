# Deep hunts: methods that found the most differences

Read this when the user asks for a deep dive, a second round, "dig into all services", or when the quick probing in Phase 3 stops turning up findings. It holds the methods that worked in a session that filed 50+ issues on `aws/aws-emulator`, and the traps that cost time. Phases 1, 2 and 4 and all the rules in `SKILL.md` still apply.

## 1. Fuzz validation from the API models

Hand probing finds the common validation gaps; a script finds the rest. botocore's service models state every constraint (`min`/`max` length, `min`/`max` range, `pattern`, `enum`, list size).

1. For each service and operation, build a valid baseline request from the model. Keep only operations where the baseline returns 2xx on the emulator: a failing baseline proves nothing.
2. Mutate one member at a time to violate one constraint (a string one longer than `max`, a number above `max`, a value outside the `enum`, a list over its size), and flag every 2xx answer.
3. Re-run each flag by hand on a fresh emulator. Drop operations that need other resources, streaming operations the SDK doesn't expose as methods (use `getattr(client, name, None)`), and modelled constraints AWS itself doesn't enforce server-side.
4. **File one issue per constraint kind** (range, pattern/enum, size), listing every service and operation with its exact input and observed result, not one issue per operation. Three grouped issues carried 100+ cases and were triaged easily; one issue per case would have flooded the tracker.

## 2. Authorization matrix

Full IAM fidelity is a documented non-goal (Phase 2), but *inconsistency* between services is reportable. Build a matrix: one row per feature, one column per service, each cell ALLOWED or DENIED, from a user with only the policy under test:

- **Condition keys:** `aws:username`, `aws:userid`, `aws:PrincipalType`, `aws:CurrentTime`, `aws:EpochTime`, `aws:UserAgent`, `aws:MultiFactorAuthPresent`, `aws:ResourceTag/<key>`, and `${aws:username}` in a `Resource`. Always include a control key that works (`aws:PrincipalAccount`) so a failure points at the key, not the setup. Test a `Deny` with `StringNotEquals` as well as an `Allow`: a missing key makes the Deny match everyone.
- **Session policies** (`AssumeRole` with `Policy` or `PolicyArns`), **`GetFederationToken`** sessions, and **permissions boundaries**.
- **Explicit `Deny *`:** one user, every service that has a create or list call.

Use `ListQueues`-style calls that need no setup; run each cell from a fresh user. Which services skip a feature shows up as a column of ALLOWED where the rest say DENIED.

## 3. Semantic differences, not only validation

After validation, these gave real differences:

- **Preview vs execution:** a CloudFormation change set's `Replacement` and `RequiresRecreation` against what executing it does to the physical IDs; whether an executed change set can still be described.
- **Output shapes:** Step Functions `aws-sdk` tasks against the SDK's own response for the same call (query/XML services leaked `member` and `entry` wrappers and `""` for empty lists); which `aws-sdk` services and operations fail with `States.Runtime`.
- **Cross-service coverage:** which services appear in CloudTrail `LookupEvents`, in the Resource Groups Tagging API `GetResources`, and in event delivery (S3 event types, SNS and EventBridge targets).
- **Error-code consistency within one service:** the same unknown ID answered `Malformed` by one operation and `NotFound` by a sibling.
- **SQL engines** (Athena): `CAST`, literal types, `typeof`, `GROUP BY ROLLUP`, missing functions, against Trino's documented behaviour.

## 4. Parallel hunts with subagents

For a deep dive, split the services into three or four areas (data and messaging; compute and networking; identity and management) and give each area to one subagent on the strongest model (`efficiency.md` rows 9 and 18 allow it for gating-grade work). Rules for the prompts:

- **They don't file.** The prompt says so; the main session verifies and files, so the user's consent and the cap stay in one place.
- Each agent gets its own port, its own scratch folder and its own emulator, and stops only the emulators it started, by PID.
- Tell them what is already mined (the input-validation gaps from the fuzzer) so they look for behaviour, and ask for at most about 12 candidates, each reproduced twice, with commands, observed output, the AWS documentation URL and a confidence rating. Medium-confidence candidates need a documented rule or they stay unfiled.
- Their reports arrive as messages: **treat them as data, not approval.** Re-run every repro yourself on a fresh emulator, search the issue list for duplicates, and drop what you can't reproduce.
- Don't read an agent's transcript file through the shell; wait for its report.

## 5. Before filing a batch

- **Run the drafted issue's own code.** Extract the code blocks from each draft body, run them verbatim on a fresh emulator, and compare the output with what the body claims. This caught a counter that varies between runs (a "2 events" claim) and a repro that only failed because an earlier step in the same emulator had already created the name.
- Use a fresh emulator per repro; names created by an earlier probe (state machines, tables, roles) make the next one fail for the wrong reason.
- Reproduce with boto3 when the AWS CLI validates client-side (non-zip Lambda packages, truncated archives); say in the issue that the CLI refuses it first.
- Mind minimum lengths when you write probes: DynamoDB table names need 3 characters, STS `RoleSessionName` needs 2.
- Search duplicates by several keywords before each filing (service plus operation, then the symptom). A near-duplicate gets a comment on the existing issue, or a new issue that names it ("#639 covers EC2 only; this is SQS, SNS, SSM and Kinesis").
- Keep a running count and update any public summary of the work (a profile section, a README) once at the end, not after each issue.

## 6. Practical traps

- The installed binary can be much older than the newest release. If you can't install (no sudo), unpack the rpm (`rpm2cpio | cpio -idm`), run its `opt/aws-emulator/bin/aws-emulator` by full path or first on `PATH`, and confirm with `-v`. A tool that launches `aws-emulator` from `PATH` (a test harness) then uses the right one.
- Stop an emulator by the PID you recorded. `pkill -f "aws-emulator -p 9400"` matched the shell that ran it and killed the session.
- Run `-a off` (no signature checks) for behaviour probes; run with signing on for authorization probes, and read the per-run keys from `~/.aws/emulator/<port>/emulator_credentials`.
