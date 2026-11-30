"""tenkm.budget: the loop's spending budget, BUDGET_TOTAL (R374-R379).

The budget is one number, in a unit chosen from the usage log: credits if any
run reported credits (kiro-cli), else dollars (Claude Code's total_cost_usd).
The two are never added (M69). Each Dispatcher pass checks it (`check`): at the
budget it stops the loop, raises a blocking operator escalation and notifies;
at 90% it raises a high one.

    from tenkm import budget
    state = budget.state(cfg)   # None when no budget is set
    budget.line(state)          # "Budget: 108 of 120 credits spent (90%)"
"""
import json
import math
import re

from . import msm, notify, usage

NEAR = 0.9  # the share of the budget at which the operator is warned (R376)
REACHED_TITLE = re.compile(r"^ESC\d+: Budget reached: ")
NEAR_TITLE = re.compile(r"^ESC\d+: Budget nearly reached: .* of (?P<total>.+) spent "
                        r"\(\d+%\)$")


class BadBudget(ValueError):
    """BUDGET_TOTAL is set but not a number above 0."""


def parse(text):
    """A budget value: None for empty, else a finite number above 0; BadBudget
    otherwise."""
    text = (text or "").strip()
    if not text:
        return None
    try:
        value = float(text)
    except ValueError:
        value = None
    if value is None or not math.isfinite(value) or value <= 0:
        raise BadBudget(f"BUDGET_TOTAL {text!r} is not a number above 0")
    return value


def total(cfg):
    """The budget, or None when none is set; BadBudget when it isn't valid."""
    return parse(cfg.get("BUDGET_TOTAL"))


def tally(cfg):
    """(amount, unit, mixed) over the whole usage log (R374): the sum of the runs'
    credits, unit "credits", if any run reported credits; else the sum of their
    total_cost_usd, unit "dollars". mixed: credits are counted and some runs
    reported dollars, which aren't. An unreadable log is nothing spent."""
    cost = credits = 0
    any_credits = any_cost = False
    try:
        with open(cfg.usage_log, encoding="utf-8", errors="replace") as f:
            for line in f:
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(rec, dict):
                    continue
                if usage.is_number(rec.get("credits")):
                    credits += rec["credits"]
                    any_credits = True
                if usage.is_number(rec.get("total_cost_usd")):
                    cost += rec["total_cost_usd"]
                    any_cost = True
    except OSError:
        pass
    if any_credits:
        return credits, "credits", any_cost
    return cost, "dollars", False


def spent(cfg):
    """(amount, unit): tally without the mixed flag."""
    return tally(cfg)[:2]


def amount(value, unit):
    """A sum in its unit: "$12.30" or "123.4 credits"."""
    if unit == "dollars":
        return f"${value:,.2f}"
    return f"{value:,.2f}".rstrip("0").rstrip(".") + " credits"


def spent_text(spend, limit, unit):
    """ "123.4 of 120 credits spent" or "$12.30 of $120.00 spent"."""
    if unit == "dollars":
        return f"{amount(spend, unit)} of {amount(limit, unit)} spent"
    return f"{amount(spend, unit)[:-len(' credits')]} of {amount(limit, unit)} spent"


def percent(spend, limit):
    return int(math.floor(100 * spend / limit))


def state(cfg):
    """The budget for reports (R379): None when none is set, {"error": message}
    when BUDGET_TOTAL isn't valid, else {"total", "spent", "unit", "mixed",
    "percent", "source"}."""
    try:
        limit = total(cfg)
    except BadBudget as e:
        return {"error": str(e), "source": cfg.source("BUDGET_TOTAL")}
    if limit is None:
        return None
    spend, unit, mixed = tally(cfg)
    return {"total": limit, "spent": spend, "unit": unit, "mixed": mixed,
            "percent": percent(spend, limit), "source": cfg.source("BUDGET_TOTAL")}


MIXED = " (credits: some runs report credits; dollars are not counted)"


def line(s):
    """The status report's budget line (R379), or None without a budget."""
    if s is None:
        return None
    if "error" in s:
        return f"Budget: {s['error']} (from {s['source']}); not checked"
    return (f"Budget: {spent_text(s['spent'], s['total'], s['unit'])} ({s['percent']}%)"
            + (MIXED if s.get("mixed") else ""))


def _own(m, title):
    """The Dispatcher's operator escalations (no assigner_session: an agent's issue
    can't pass for one, R375) whose title matches, oldest first."""
    issues = m.list("issue", json.dumps({"type": "escalation", "assignee_role": "operator",
                                         "assigner_session": None}))
    return sorted((i for i in issues if title.match(i.get("title") or "")),
                  key=lambda i: i["created_at"])


def _how(cfg, s, resume=True):
    source = s["source"] or "?"
    where = {"environment": "the environment, which overrides `10km config`",
             "config.json": "`10km config set`",
             "host.env": "host.env", "config.env": "config.env"}.get(source, source)
    return (f"BUDGET_TOTAL is {cfg.get('BUDGET_TOTAL')} (set in {where}); spend is the "
            f"sum of every run's {'credits' if s['unit'] == 'credits' else 'total_cost_usd'}"
            " in the usage log. To go on, raise the budget (`10km config set budget.total "
            "<amount>`) or remove it (`10km config unset budget.total`), and resolve this "
            "escalation (`msm issue update <id> '{\"status\": \"resolved\", \"resolution\": "
            "\"...\"}'`)" + (", then `10km resume`." if resume else "."))


def check(cfg, notice, log):
    """R375-R378: one Dispatcher pass's budget check; it never raises, so it can't
    stop a pass. notice(title, body, priority, key) queues a notification;
    log(message) logs."""
    try:
        _check(cfg, notice, log)
    except Exception as e:  # R375: the next pass tries again
        log(f"budget not checked: {e}")
        notice("Budget check failed", f"The Dispatcher could not check the budget: {e}. "
               "It tries again each pass.", "critical", key="budget-check-failed")
        return
    try:
        notify.forget(cfg, "budget-check-failed")
    except Exception as e:  # noqa: BLE001: never stop a pass (R375)
        log(f"budget: couldn't clear the failure notice: {e}")


def _check(cfg, notice, log):
    s = state(cfg)
    if s is not None and "error" in s:  # R378
        notice("Budget not checked", f"{s['error']} (from {s['source']}). Fix it with "
               "`10km config set budget.total <amount>` or remove it with `10km config unset "
               "budget.total`.", "critical", key="budget-invalid")
        log(f"budget not checked: {s['error']}")
        return
    notify.forget(cfg, "budget-invalid")  # valid or unset: notify again next time
    if s is None:
        return
    text = spent_text(s["spent"], s["total"], s["unit"])
    if s["spent"] >= s["total"]:
        issue = _reached(cfg, s, text, log)
        if issue is not None:
            notice(f"Budget reached: {text}", f"{issue['title']}. The loop is stopped. "
                   "Raise or remove the budget, resolve the escalation, then `10km resume`.",
                   "critical", key=f"budget-reached-{issue['id']}")
    elif s["spent"] >= NEAR * s["total"]:
        _near(cfg, s, text, log)


def _reached(cfg, s, text, log):
    """R375 R377: stop the loop, and escalate unless an escalation is open, or the
    loop's current stop already names the budget: its escalation was raised with
    it, so answering or resolving that before raising the budget brings no new one.
    A stop for another reason gets the budget added to its reason. Returns the open
    escalation to notify of, or None."""
    from .dispatch import next_escalation
    reached = f"budget reached: {text}"
    with msm.transaction(cfg.db) as m:
        loop = m.loop_get()
        reason = loop["reason"] or ""
        marked = bool(loop["stopped"]) and "budget reached:" in reason
        if not loop["stopped"]:
            m.loop_stop(reached)
            log(f"stopped the loop: {reached}")
        elif not marked:  # an earlier stop keeps its reason, and names the budget too
            m.loop_stop(f"{reason}; {reached}" if reason else reached)
        opened = [i for i in _own(m, REACHED_TITLE) if i["status"] == "open"]
        if opened:
            return opened[0]
        if marked:
            return None  # answered or resolved during this stop: wait for the resume
        issue = m.create("issue", {
            "type": "escalation",
            "title": f"{next_escalation(m)}: Budget reached: {text}",
            "description": "The loop has reached its budget, so the Dispatcher stopped it. "
                           + _how(cfg, s) + " If the budget is still reached after the "
                           "resume, the next Dispatcher pass stops the loop again.",
            "assignee_role": "operator", "severity": "blocking"})
        log(f"escalated: {reached}")
        return issue


def _near(cfg, s, text, log):
    """R376: one high escalation per budget total, whatever became of it."""
    from .dispatch import next_escalation
    limit = amount(s["total"], s["unit"])
    with msm.transaction(cfg.db) as m:
        for i in _own(m, NEAR_TITLE):
            if NEAR_TITLE.match(i["title"]).group("total") == limit:
                return
        m.create("issue", {
            "type": "escalation",
            "title": f"{next_escalation(m)}: Budget nearly reached: {text} ({s['percent']}%)",
            "description": f"The loop has spent {s['percent']}% of its budget. At the budget "
                           "the Dispatcher stops the loop. " + _how(cfg, s, resume=False),
            "assignee_role": "operator", "severity": "high"})
        log(f"escalated: budget nearly reached: {text}")
