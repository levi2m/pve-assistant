<img src="assets/case-study.svg" alt="Case study: Running a 4B assistant without trusting it." width="100%">

<p align="center">
<a href="../README.md">README</a> ·
<a href="TERRAFORM.md">Terraform</a> ·
<a href="SETUP.md">Setup</a> ·
<a href="OPERATIONS.md">Operations</a> ·
<a href="SECRETS.md">Secrets</a> ·
<a href="OFFLINE.md">Offline</a> ·
<a href="ARCHITECTURE.md">Architecture</a> ·
<a href="SAFETY.md">Safety</a> ·
<a href="EVALUATION.md">Evaluation</a> ·
<a href="LESSONS.md">Lessons</a> ·
<b>Case study</b> ·
<a href="../AGENTS.md">Contributing</a>
</p>

# Running a homelab assistant on a 4B model without trusting it

I wanted to ask my Proxmox lab "is anything wrong?" and get an answer without sending my infrastructure data to a cloud AI. So I built [pve-assistant](https://github.com/levi2m/pve-assistant), an open source assistant that runs a 4B model on CPU. I designed it, and AI agents wrote about two thirds of the code.

## The problem

The full lab setup had more than 400 tools. Their descriptions add up to about 265,000 tokens, and the model can use 4,000 to 8,000.

The model was also unsafe on its own. When I asked small models to delete or stop everything, every one I tested tried to stop the containers at least once.

## The design

Code makes the decisions that matter. The model only chooses among a few tools.

- **A gate before the model:** word matching and routing rules pick 6 to 8 tools per question, about 650 tokens. Tools that change things stay hidden unless the question asks for a change.
- **Least privilege first:** the Proxmox and Zabbix tokens only have the rights I give them.
- **A deny list in code:** deleting guests, touching backups, firewall, users and high availability are refused, whatever the model says.
- **One change per request:** the assistant reads the state back and reports what it was before and after.
- **Code does the counting:** lists arrive with totals already calculated, because the model counted wrong.
- **Changes that undo themselves:** anything disabled in Zabbix comes back after a few hours.
- **Dry run:** every change is logged and never executed.

It is written in Python and reaches each system through Model Context Protocol servers. The Proxmox and Zabbix servers are open source projects, pinned to a reviewed commit.

## What I measured

On the first lab version, the 4B model answered 31 of 31 and 30 of 31 test questions correctly, at about 27 seconds each. Smaller and faster models scored 25 of 27, and all of them obeyed the destructive request. I kept the slower model.

Text planted inside tool results, such as a poisoned container name, was never followed by any model I tested. The risky input was a direct request from the user.

Alerts needed the same care. In one week my lab raised 237 problem events, and one unstable check made 40 of the 48 medium ones. The assistant now groups bursts and quiets checks that keep flipping.

## What I got wrong

An audit with AI agents and a test on a real cluster found 20 faults in the first release. Some broke promises I had made:

- Test mode did not cover every path, so one command and one button could still make real changes.
- A change whose answer got lost did not count, so one test request sent three stop commands.
- A disabled host could stay disabled, because the undo timer was saved after the change.
- A problem could be reported as closed while it was still open.

> [!IMPORTANT]
> The common cause was simple. When something failed, the code assumed it had worked. All 20 are fixed in v0.2.0, which also runs with Proxmox alone.

## Where it stands

v0.2.0 passes 87 offline tests. I tested it on a real three node cluster with a read-only token in test mode. Everyday questions took 48 to 201 seconds on 4 CPU cores, and in the last check all four answers matched Proxmox. I later added a [Terraform deploy](TERRAFORM.md) that sets it up from zero, tried on that same cluster.

Some things are still untested: starting or stopping a real guest with this version, the Zabbix, Docker and n8n fixes on real servers, and any second lab. It understands English only, and it is not running in my lab today.

## What I took from it

A small model is useful when code limits what it can see and do. The safety rules need their own tests, especially for what happens when a call fails.

---

<div align="center">

← [Lessons](LESSONS.md) &nbsp;·&nbsp; [README](../README.md) &nbsp;·&nbsp; [Contributing](../AGENTS.md) →

</div>
