# Agents

An agent is a workspace object that defines how a voice assistant behaves: which model it uses,
what it knows, how it speaks, and which rules it follows.

## Anatomy

| Part | What it holds |
|---|---|
| Instructions | Seven sections: role, goal, personality and tone, conversation flow, knowledge, rules and boundaries, ending the conversation |
| Opening line | Said first when a conversation starts (empty: the user speaks first) |
| Model | A provider credential with the LLM kind, a model name, temperature and max reply length |
| Voice | A text-to-speech credential and voice (preview it before choosing; used by browser voice and phone calls) |
| Variables | Named values such as `business_name`, each with a default, inserted with `{{name}}` |
| Language and timezone | Reply language and the zone used for the current date and time |

### The final prompt

The platform builds the prompt the model receives, in a fixed order:

1. **Voice style rules** (built in): short spoken sentences, no markdown or lists, one question at
   a time, numbers said aloud, read details back to confirm, never invent facts.
2. **Your sections**, in the order above. Empty sections are left out.
3. **Conversation context**: today, the time, the agent name and, for non-English agents,
   "Always reply in <language>".

Use **View final prompt** in the editor to see exactly what is sent.

### Variables

Built in: `{{current_date}}`, `{{current_time}}`, `{{timezone}}`, `{{agent_name}}`.
Custom variables are declared in the Variables tab and can be overridden when a conversation
starts (the playground shows a field for each). Values are filled in directly, because small local
models handle placeholders poorly. Every value is fixed when a conversation starts, so the prompt
does not change between turns and providers can reuse their prompt cache.

Undefined variables are reported in the preview and block publishing.

## Drafts and versions

* Editing changes the **draft**. **Save draft** stores it.
* **Publish** saves the draft as version `N+1`, which can never change afterwards. Publishing
  requires a model and no undefined variables.
* **Restore to draft** copies any version back into the draft.
* Each conversation records whether it used the draft or a version number, and freezes its
  configuration and prompt at start: later edits never change a conversation in progress.

## Playground

A text chat with the real model. Each reply shows time to the first word, total time, tokens and
the model. If a model reasoned silently before answering, the playground warns about it, because
that delay is noticeable in voice. Conversations are saved and listed per agent.

## Templates

Receptionist, Customer support, Appointment booking and Lead qualification fill every section.
Replace the bracketed placeholders, for example `[Monday to Friday, 9 am to 6 pm]`.

## Writing good instructions for voice

* Keep sections short and concrete. Long prompts slow small local models down.
* Put the steps of the conversation in **Conversation flow**, in order.
* Put facts in **Knowledge**, not in the role or goal.
* Say what to do when the agent cannot help (take a message, offer a callback).
* Test edge cases in the playground: closed days, unclear requests, off-topic questions.

## Tools

On the **Tools** tab, tick the workspace tools the agent may call (create them on the Tools
page first; see [tools.md](tools.md)). When an agent has tools, the compiled prompt gains a short
"Using tools" section: say a few words before calling a tool, never read raw output aloud, and
never invent results. The playground shows each tool call with its status and time.

## Knowledge

On the **Knowledge** tab, attach knowledge bases and choose whether to look up before every
reply or let the model search when needed. See [knowledge.md](knowledge.md).

## Workflow

On the **Workflow** tab you can turn the agent into a guided conversation: steps that collect
details, decisions, tool calls and endings on a canvas. See [workflows.md](workflows.md).

## Conversation history sent to the model

The greeting stays a real assistant turn (after a short "(The conversation started.)"
placeholder, because some providers require the first message to be from the user), and
back-to-back messages from the same side are merged. Small models follow instructions much more
reliably this way.

## API

See [api.md](api.md): `/v1/agents`, `/v1/agent-templates`, `/v1/agents/{id}/publish`,
`/v1/agents/{id}/prompt-preview`, `/v1/agents/{id}/conversations` and the streaming
`/v1/conversations/{id}/messages` endpoint.

## Phone calls

The same agent answers phone numbers and runs campaigns. Phone-only settings (keypad input,
transfer to a person) are on the **Model and voice** tab under **Phone calls**; see
[telephony.md](telephony.md#during-a-call).
