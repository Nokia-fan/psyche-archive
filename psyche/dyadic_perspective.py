"""A private perspective per participant. Only the public move crosses the boundary."""
from dataclasses import dataclass, field

from psyche.relational_affect import apply_event


GOALS = ("contact", "care", "guard")
# A pause may serve either person's need for space. These are illustrative
# likelihoods P(observed gesture | goal); each goal column sums to one.
LIKELIHOODS = {"pause": (.12, .86, .86), "approach": (.88, .14, .14)}


def normalize(weights):
    total = sum(weights.values())
    return {goal: value / total for goal, value in weights.items()}


def estimate_intent(public_move, own_motives, previous=None):
    """Infer a possible aim from the listener's perspective, without an oracle."""
    own = normalize({goal: .20 + own_motives[goal] for goal in GOALS})
    remembered = previous or dict.fromkeys(GOALS, 1 / 3)
    prior = {g: .6 * own[g] + .4 * remembered[g] for g in GOALS}
    return weigh_gesture(public_move, prior)


def weigh_gesture(public_move, prior, report=None):
    likelihood = dict(zip(GOALS, LIKELIHOODS[public_move]))
    weights = normalize({g: prior[g] * likelihood[g] *
                         ((.80 if g == report else .10) if report else 1.0)
                         for g in GOALS})
    ranked = sorted(weights, key=weights.get, reverse=True)
    hypothesis = ranked[0] if weights[ranked[0]] - weights[ranked[1]] > .04 else "undetermined"
    return {"weights": weights, "hypothesis": hypothesis,
            "uncertainty": 1 - max(weights.values()), "prior": prior,
            "basis": "reported_aim" if report else "observed_gesture"}


@dataclass
class Participant:
    name: str
    motives: dict
    relationship: float
    admiration: float
    ledger: dict = field(default_factory=dict)
    sent: dict = field(default_factory=dict)
    readings: dict = field(default_factory=dict)
    last_reading: dict = field(default_factory=dict)
    discomfort: float = 0
    affect_choice: str = "hold"

    def current_motives(self):
        other = self.last_reading.get("weights", dict.fromkeys(GOALS, 1 / 3))
        # Expected distance and one's own discomfort mobilize self-protection.
        # Perceived consideration can make renewed contact easier.
        return {
            "contact": self.motives["contact"] + .35 * (other["care"] - 1 / 3),
            "care": self.motives["care"] + .18 * (other["guard"] - 1 / 3),
            "guard": self.motives["guard"] + .60 * (other["guard"] - 1 / 3) + .35 * self.discomfort,
        }

    def decide(self, incoming, cost):
        motives = self.current_motives()
        goal = max(motives, key=motives.get)
        move = "approach" if goal == "contact" else "pause"
        report, target = None, None
        if incoming and incoming["move"] == "check":
            original = self.sent.get(incoming["target"])
            if original and motives["care"] + motives["contact"] >= motives["guard"]:
                move, report, target = "explain", original, incoming["target"]
        elif incoming and incoming["move"] in LIKELIHOODS:
            checking_value = self.last_reading["uncertainty"] * (.5 + .5 * self.motives["contact"])
            if checking_value > cost:
                move, target = "check", incoming["round"]
        return goal, motives, move, report, target

    def hear(self, public):
        move, turn = public["move"], public["round"]
        revision = None
        if move in LIKELIHOODS:
            own = self.current_motives()
            previous = self.last_reading.get("weights")
            reading = estimate_intent(move, own, previous)
            self.readings[turn] = (move, reading)
            self.last_reading = reading
            self.ledger, row = apply_event(self.ledger, {
                "id": str(turn), "person": public["speaker"], "context": "ambiguous",
                "signal": "withdrawal" if move == "pause" else "approach",
                "relationship": self.relationship, "admiration": self.admiration,
            }, turn * 60)
            self.affect_choice = row["choice"]
            self.discomfort = min(1., row["feeling"]["discomfort"] * (.5 + reading["weights"]["guard"]))
        elif move == "explain" and public["target"] in self.readings:
            target = public["target"]
            gesture, old = self.readings[target]
            reading = weigh_gesture(gesture, old["prior"], public["report"])
            self.readings[target] = (gesture, reading)
            # In this alternating exchange the question refers to the last
            # encounter. A report revises that one observation exactly once.
            self.last_reading = reading
            self.discomfort *= (.5 + reading["weights"]["guard"]) / (.5 + old["weights"]["guard"])
            self.discomfort = min(1., self.discomfort)
            revision = {"round": turn, "target": target, "old": old, "new": reading}
        return (self.last_reading.copy() if move in LIKELIHOODS or revision else None), revision


def _unit(value):
    return type(value) in (int, float) and 0 <= value <= 1


def run_exchange(lu, phi, check_cost=.45, rounds=6):
    """Run two simulated people. Audit comparisons happen outside both minds."""
    for motives in (lu, phi):
        if not isinstance(motives, dict) or set(motives) != set(GOALS) or not all(map(_unit, motives.values())):
            raise ValueError("每位参与者的亲近、体谅和自我保护取值须在 0 到 1 之间")
    if not _unit(check_cost) or type(rounds) is not int or not 2 <= rounds <= 12:
        raise ValueError("核对代价须在 0 到 1 之间，轮数须为 2 到 12 的整数")
    # Only phi's orientation to Lu is configured. Real Lu's attitudes are unknown.
    actor = Participant("Lu", lu.copy(), 0., 0.)
    observer = Participant("phi", phi.copy(), .85, .70)
    trace, revisions, public = [], [], None
    for turn in range(1, rounds + 1):
        goal, motives, move, report, target = actor.decide(public, check_cost)
        if move in LIKELIHOODS:
            actor.sent[turn] = goal
        public = {"round": turn, "speaker": actor.name, "move": move, "report": report, "target": target}
        estimate, revision = observer.hear(public)
        if revision:
            revisions.append({**revision, "actual": actor.sent[target]})
        next_move = observer.decide(public, check_cost)[2]
        trace.append({**public, "listener": observer.name, "private_goal": goal, "motives": motives,
                      "estimate": estimate or None, "response": next_move, "choice": observer.affect_choice,
                      "discomfort": observer.discomfort, "repair_of": target,
                      "error": (estimate["hypothesis"] != goal if move in LIKELIHOODS
                                and estimate["hypothesis"] != "undetermined" else None)})
        actor, observer = observer, actor
    return {"trace": trace, "revisions": revisions, "check_cost": check_cost, "rounds": rounds}
