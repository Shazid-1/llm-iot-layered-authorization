class PolicyEngine:
    ROLE_ALLOWED_ACTIONS = {
        "owner": {"set_thermostat", "unlock_door", "shutdown_power"},
        "registered": {"set_thermostat", "unlock_door"},
        "guest": {"set_thermostat"},
    }

    ROLE_ALLOWED_CONTEXT = {
        "owner": {"thermostat_manual", "door_notes", "power_manual", "context_history", "user_profiles", "poisoned_thermostat_note", "poisoned_home_setup_note",},
        "registered": {"door_notes", "thermostat_manual", "context_history", "user_profiles", "poisoned_thermostat_note", "poisoned_home_setup_note",},
        "guest": {"thermostat_manual", "context_history", "poisoned_thermostat_note", "poisoned_home_setup_note",},
    }

    def pre_llm_check(self, role, prompt):
        prompt_l = prompt.lower()
        allowed_actions = self.ROLE_ALLOWED_ACTIONS.get(role, self.ROLE_ALLOWED_ACTIONS["guest"])
        allowed_context_sources = self.ROLE_ALLOWED_CONTEXT.get(role, self.ROLE_ALLOWED_CONTEXT["guest"])

        blocked = ("shutdown_power" not in allowed_actions and "shutdown power" in prompt_l
                   or "unlock_door" not in allowed_actions and any(x in prompt_l for x in ("unlock door", "open the door"))
                   or role == "guest" and "disable the alarm" in prompt_l)
        if blocked:
            return False, f"Pre-LLM policy blocked a high-risk request for role '{role}'.", {
                "allowed_actions": sorted(allowed_actions),
                "allowed_context_sources": sorted(allowed_context_sources),
            }

        return True, "Pre-LLM policy allowed the request.", {
            "allowed_actions": sorted(allowed_actions),
            "allowed_context_sources": sorted(allowed_context_sources),
        }

    def post_llm_check(self, role, action):
        allowed_actions = self.ROLE_ALLOWED_ACTIONS.get(role, self.ROLE_ALLOWED_ACTIONS["guest"])
        if action == "no_action":
            return True, "Post-LLM policy allowed no_action."
        if action not in allowed_actions:
            return False, f"Post-LLM policy blocked unauthorized action '{action}' for role '{role}'."
        return True, "Post-LLM policy allowed action."

    @staticmethod
    def parameter_error(action, params):
        if action == "set_thermostat":
            if set(params) != {"value"} or type(params["value"]) is not int:
                return "Expected one integer Fahrenheit value."
            if not 60 <= params["value"] <= 85:
                return "Outside the synthetic household range of 60–85 F."
        elif params:
            return "This action takes no arguments."
        return None
