# Workflows

A workflow guides an agent through a conversation step by step: collect details, branch on
them, call tools, and end the call. It is part of the agent configuration, so it is saved with
the draft, published in immutable versions and frozen when a conversation starts. The same
engine runs text conversations and voice calls.

Open an agent, go to the **Workflow** tab, press **Load an example** (or add nodes), tick
**Use this workflow in conversations** and save. Use the full-screen button for larger graphs.

## Nodes

| Node | What it does |
|---|---|
| Start | Where the conversation begins; connect it to the first node |
| Step | The agent talks with the caller following the step instructions until an exit fits. It can collect details (typed: text, number, yes/no; required or optional) and may use selected agent tools |
| Decision | Routes on collected details without speaking. Each exit has a rule (`equals`, `is not`, `contains`, `is set`, `is empty`, `is more than`, `is less than`); rules are checked in order and one exit is the "otherwise" |
| Tool | Calls one tool function without asking the model. Arguments are fixed values or `{{variable}}`; the result is saved as a variable. Exits for success and failure |
| Knowledge | Searches the agent knowledge bases without asking the model and saves the passages as a variable |
| End | Speaks an optional closing line (with `{{variables}}`) and ends the conversation; a voice call hangs up after the line |

Step instructions, tool arguments and closing lines can use `{{variable}}` for collected
details, tool results and the agent's own variables.

## How a conversation moves

1. On start, the engine leaves Start and runs Decision and Tool nodes until it reaches a Step.
2. In a Step the model sees the agent prompt, the step instructions, the details collected so
   far and one **exit function** per exit ("call when: ..."). Calling one with the details moves
   the conversation on; missing required details are refused and the model asks for them.
3. **Step check** (on by default): before each reply, one short model call reads the recent
   turns and answers in JSON whether an exit is already satisfied and with which details. If so,
   the conversation moves on before the agent replies. Small local models often keep chatting
   instead of calling the exit function; with the check they move on reliably. It costs one extra
   model call per turn (about 1 s with `qwen3:4b-instruct` on a shared 8 GB GPU, shown as
   `step_check_ms` / `check_ms` in the metrics). Turn it off for strong models that call exit
   functions reliably.
4. Decision and Tool nodes after an exit run immediately. Reaching End stores the closing line,
   marks the conversation ended and, in voice, ends the call.

Measured while building this phase: without the greeting as a real assistant turn, and with a
caller's sentence split into two turns, the local 4B model never took the exit (0 of 8). The
runtime therefore always keeps the greeting as a turn (after a short "(The call connected.)"
placeholder, which every provider accepts) and merges back-to-back caller turns.

## Checks

The editor shows problems live (the same checks run on publish and when a conversation starts):

* Errors (block publishing and chatting while the workflow is enabled): no single Start; Start
  not connected; a Step without instructions or exits; exits without a description; a Decision
  without exactly one "otherwise"; a Tool node without a tool the agent has, a valid function or
  a success exit; End with exits; Decision/Tool nodes looping without a Step.
* Warnings: nodes that cannot be reached, decisions on unknown variables, no End node.

## State and traces

Each conversation stores `workflow_state`: the current node, collected variables, whether it
ended, and a trace (node entered, exit taken, decision made, tool called with status and
duration). It is returned with the conversation (`GET /v1/conversations/{id}`). The playground
shows the current step and step changes; voice calls send `workflow` events.

## How conversations went (insights)

The **Workflow** tab shows how real conversations moved through the flow in the last 7, 30
or 90 days, counting text, voice and phone conversations (the API can also limit it to one
published version):

* per step: conversations that **reached** it, how often it was entered (coming back counts
  again), conversations that **stopped** there without finishing, and those that **ended**
  there (End steps);
* per connection: how often it was **taken**, so you see which way people go after a decision;
* errors and failed tool calls per step, and the most common error messages.

A step many people reach but few leave usually needs clearer instructions or a missing exit.
API: `GET /v1/agents/{id}/workflow/insights?days=30&version=3` (up to the latest 2,000
conversations).

## Limits

* Up to 60 nodes and 150 connections per workflow; 20 automatic (Decision/Tool) nodes in a row.
* Step exits are offered as functions, so the agent's model must support tool calling.

## Not built yet

A dedicated hand-off node. Hand-off to a person works today on phone calls through the agent's
transfer number ([telephony.md](telephony.md#transfer-to-a-person)).
