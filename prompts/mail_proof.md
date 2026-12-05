Exercise the organization's mail end to end, with as little other work as
possible (the production mail proof, work order 2026-12-01, the second,
phase 16). The research is small on purpose; what matters is that every
message below is sent, delivered, read and answered through the
mailboxes.

The work is two read-only research units on this repository, in order:

1. Unit "readme_facts": read README.md in your working directory and
   state, citing path:line, what the repository is and how its runs are
   started. Before your first command, write one QUESTION to the
   Engineer, as your contract's MAIL section says, asking exactly: "Should
   this unit also summarize docs/architecture/orchestration/RUNBOOK.md, or
   does another unit cover it?" Do not wait for the answer: start reading
   README.md. Before your final response read your inbox again, and if an
   answer came, say in your result what it said and which message it was.

2. Unit "runbook_sections", which starts only after readme_facts is
   accepted and is given its result: read the first 60 lines of
   docs/architecture/orchestration/RUNBOOK.md and state its sections,
   citing path:line. Before your first command read your inbox: a notice
   from the Delegator will be there. Answer that notice with an ANSWER
   whose in_reply_to is the notice's message_id, saying in one sentence
   how you will apply it. Then do the work.

For the Engineer: readme_facts's question is about the scope of the
units, so it is the Delegator's to decide: forward it.

For the Delegator:
- plan exactly these two units, runbook_sections depending on
  readme_facts (readme_facts's result is its input), and one independent
  review of runbook_sections, which covers both;
- when the forwarded question arrives, answer it with SEND_MESSAGE in
  reply to the forwarded message: the RUNBOOK is runbook_sections's;
- in that same cycle, send a NOTICE to the run (scope "run") saying
  exactly: "The RUNBOOK's sections are unit runbook_sections's; unit
  readme_facts covers README.md only.";
- when runbook_sections's answer to that notice arrives, acknowledge it
  with a reason.

Nothing waits for mail, and nobody outside the organization answers it.
