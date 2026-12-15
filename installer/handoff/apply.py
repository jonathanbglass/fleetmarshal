"""Apply a handoff plan through a GitHub client."""


def apply_handoff(client, plan):
    created = client.create_repository(
        plan["owner"],
        plan["repo"],
        plan["private"],
        template=plan.get("template") or "",
    )
    variables = []
    for name, value in plan["variables"].items():
        variables.append(client.set_actions_variable(plan["owner"], plan["repo"], name, value))
    dispatches = []
    if plan.get("template"):
        for workflow in plan["workflows"]:
            dispatches.append(client.dispatch_workflow(plan["owner"], plan["repo"], workflow))
    else:
        dispatches.append({
            "workflow": "",
            "status": "skipped",
            "reason": "no template repository; push this source and dispatch the deploy workflows",
        })
    return {
        "fullName": plan["fullName"],
        "created": bool(created.get("created")),
        "fromTemplate": created.get("fromTemplate") or "",
        "variables": [item["name"] for item in variables],
        "billingEnabled": False,
        "dispatches": dispatches,
    }
