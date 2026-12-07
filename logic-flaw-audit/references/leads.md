# Leads per stack

Grep patterns that find **candidates** for each category in `SKILL.md`. A lead is never a finding: read the path
from the entry point to the data and prove it with a runtime test. Use `rg -n` (or `grep -rnE`) from the repository
root, skipping build output and vendored code.

## Entry points (map these first)

| Stack | Pattern |
|---|---|
| Spring | `@(Get\|Post\|Put\|Patch\|Delete\|Request)Mapping`, `@RestController`, `RouterFunction` |
| JAX-RS | `@Path`, `@(GET\|POST\|PUT\|DELETE)` |
| Express / NestJS | `\b(app\|router)\.(get\|post\|put\|patch\|delete)\(`, `@(Get\|Post\|Put\|Patch\|Delete)\(` |
| Django | `path\(\|re_path\(`, `class .*View`, `@api_view` |
| Flask / FastAPI | `@(app\|bp\|router)\.(route\|get\|post\|put\|patch\|delete)` |
| Rails | `config/routes.rb`, `def (create\|update\|destroy\|show)` |
| Go | `HandleFunc\(\|\.(GET\|POST\|PUT\|DELETE)\(\|mux\.Handle` |

## Object-level authorization (IDOR)

- Loads by a request-supplied id with no owner or tenant in the query:
  - Java: `findById\(|getById\(|getReferenceById\(|em\.find\(`
  - JS/TS: `findById\(|findByPk\(|findOne\(\{ *where: *\{ *id`
  - Python: `objects\.get\(pk=|objects\.get\(id=|get_object_or_404\(|session\.get\(`
  - Rails: `\.find\(params\[`
  - Go: `WHERE id = \$1` with no second condition
- Then check the same handler for an owner, tenant or role condition. Absent, or only on the read path → candidate.
- Path id versus body id: `@PathVariable` / `req.params.id` used for the check while `body.id` / `dto.getId()` is
  used for the write.

## Function-level authorization

- Admin or internal routes: `admin|internal|manage|debug|ops|support` in paths.
- Method security present on some handlers but not their siblings: `@PreAuthorize|@Secured|@RolesAllowed`,
  `permission_classes`, `before_action :authorize`, `@UseGuards`.
- Security configuration with broad permits: `permitAll\(\)|anyRequest\(\)\.permitAll|AllowAny|skip_before_action`.

## Fail-open and faulty conditions

- `catch .*\{[^}]*return true`, `except.*:\s*return True`, `rescue.*true`
- An authorization helper whose last line is `return true` / `return True`.
- `sendError\(|res\.status\(40[13]\)` not followed by `return`.
- Comparisons of two request-sourced values: both sides read from `request`, `req.body`, `params` or the DTO.

## Trusting client values

- Request fields named `price|amount|total|discount|currency|role|isAdmin|tenant|ownerId|userId|status|paid|verified`
  read from the body, query or a client-controllable header (`X-User`, `X-Role`, `X-Tenant`).
- Hidden form inputs: `type="hidden"` carrying any of the above.

## Mass assignment

- Java: `BeanUtils\.copyProperties\(|ModelMapper|@ModelAttribute` on an entity type, `objectMapper\.updateValue`
- JS/TS: `Object\.assign\([^,]+, *req\.body|\{ *\.\.\.req\.body|\.update\(req\.body|\.create\(req\.body`
- Python: `\*\*request\.(data|json|POST)|serializer.*fields *= *'__all__'|setattr\(.*request`
- Rails: `params\.permit!|update\(params\[|attr_accessible`

## Quantities, amounts and limits

- Money as floating point: `double|float|Float|parseFloat|Number\(` near `price|amount|total|balance`.
- Unchecked arithmetic on totals: `\*\s*quantity|\+=\s*amount` without range validation; `Math\.addExact` absent in Java.
- Limits: `limit|quota|max|remaining|redeemed|usedCount|attempts`; check whether the limit is both checked and
  recorded in one atomic step.

## Workflow and state

- State fields: `status|state|stage|step` assigned from request data, or `setStatus\(` reachable from a handler.
- Transition logic spread across handlers instead of one transition function; any handler for a later step that
  doesn't check the earlier state.

## Races on business invariants

- Check-then-act: a read (`get|find|select`) of a balance, stock, coupon or quota, a comparison, then a write, in
  one method without `@Transactional` with a lock, `SELECT ... FOR UPDATE`, a conditional `UPDATE ... WHERE`, a
  version column (`@Version`), or a unique constraint.
- "Once" rules without a unique index: `redeemed|used|claimed|voted` booleans set in code.
- Money moves without an idempotency key: `charge|refund|transfer|payout|credit` handlers with no
  `Idempotency-Key` or equivalent.

## Malicious and hidden code

- Hard-coded bypasses: `== *"(admin|root|backdoor|test|debug)"`, magic headers (`X-Debug|X-Bypass|X-Internal`),
  comparisons against literal tokens or passwords.
- Time and counter triggers: `LocalDate\.now\(\)|new Date\(\)|datetime\.now\(\)|time\.Now\(\)` compared with a
  literal date; counters compared with literals that change behaviour.
- Obfuscation and dynamic code: long `base64` literals, `Base64\.getDecoder\(\)\.decode\(|atob\(|b64decode\(`,
  `eval\(|new Function\(|exec\(|Class\.forName\(|ScriptEngine|ProcessBuilder|Runtime\.getRuntime\(\)\.exec`.
- Unexpected egress: HTTP clients or sockets to literal hosts or IPs outside the project's known services.
- History: `git log -p -S'<suspicious string>'` names the commit and author that added a lead; recent changes to
  security-relevant files by an unusual author deserve a closer read.
