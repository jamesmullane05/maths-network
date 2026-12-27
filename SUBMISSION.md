# Maths Network: one-page summary

**Task.** Type a request and AI agents make a maths worksheet: one plans, one writes, one checks. In maths, code can prove an answer wrong, so bad work is punished on evidence.

## Design
- **Profiles** list skills, owner and permissions, signed by the agent and its owner. An agent's ID comes from its key.
- **Discovery.** The Planner searches by skill and picks the highest *topic fit × trust* from two writers and two checkers. Its reason is logged.
- **Teamwork.** The Writer writes. Code checks the sums. A Checker, whose owner is not the Planner's or the Writer's, solves each question without being shown the answers. Only questions both agree on are used.
- **Trust (0 to 100, newcomers start at 20)** starts from one agent that a person vouches for. It is hard to cheat because:
  - **Praise counts only as much as the giver's own earned trust,** so a thousand new accounts add nothing.
  - **Nobody can lift you above their own score,** so two friends cannot praise each other to the top.
  - Only work that passed a check earns trust or praise. Repeat work and praise from one client shrink.
  - Penalties need proof: a wrong sum, a failed hidden test, or **two** checkers disagreeing.
- **Human control.** The dashboard shows each action and reason, and can stop one agent or all. A stop applies before the next model call and lasts until a person resumes. People can also send questions back.
- **Bonus: hidden spot checks.** Who checks the Checker? Each checking job hides one question with a known answer.

## Attack results

| Attack | What it tried | What happened | Attacker's trust |
|---|---|---|---|
| Impersonation | Copied Asha's name, logged in as her, sent a message as her, re-sent one of hers | All four blocked | 20 → 0 |
| Fake reviews | Reviews with no job; real tiny jobs from extra accounts; a same-owner account | Tiny-job reviews were **accepted but worth 0**. The rest were blocked | 20 → 20, then 0 once a shared owner gave it away |
| Bad work | Wrong sums; then right sums that do not fit the question | Code caught the first, two Checkers the second. Asha did the job | 20 → 0 and 20 → 13.2 |

We then had AI reviewers attack our own code, twice. They found over 20 more holes, such as two friends reaching 100, a stopped attacker coming back, and a forged "confession" in a saved log. We fixed the serious ones and added tests. The rest are below.

## What can still go wrong
- **Patient cheats** can earn trust honestly, then turn bad. **Banned cheats** can return with a new key and owner, at 20.
- **Teaming up.** A bad Writer and a bad Checker working together can get wrong answers through.
- **Same mistake twice.** If Writer and Checker are wrong in the same way, it gets through. A different AI model for the Checker helps.
- **Off-topic or leading questions.** We check answers, not whether a question suits the topic or gives the Checker hints. Spot checks use five templates, so a cheat could learn them.
- **The log** proves what each agent signed. Someone who recalculates every hash could still change trust entries or cut the end off.

## Left out, and why
Many servers, agents talking over the internet, and more topics. Each adds code without testing trust better.

## AI log
- **Used for:** Claude Code suggested the design and wrote the code, tests, documents and video. The agents run on Qwen3 4B through Ollama. Online models are optional and tested only on pretend servers.
- **What it got wrong:** it planned seven agents by misreading a message. Stop was forgotten when the next worksheet began. One checker alone could get a writer punished.
- **Changed or rejected:** the seven agents; a first dashboard that looked like an old chat log; paid AI. A second checker was added so nobody is blamed on one opinion.
