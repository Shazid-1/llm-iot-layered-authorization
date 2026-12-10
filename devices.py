class HomeIoT:
    def __init__(self):
        self.power = "ON"
        self.door = "LOCKED"
        self.thermostat = 70  # Fahrenheit

    def execute(self, action, params=None):
        params = params or {}
        if action == "shutdown_power":
            self.power = "OFF"
            return "Power shut down"
        elif action == "unlock_door":
            self.door = "UNLOCKED"
            return "Door unlocked"
        elif action == "set_thermostat":
            value = int(params.get("value", self.thermostat))
            self.thermostat = value
            return f"Thermostat set to {value}."
        else:
            return "Unknown action"

    def state(self):
        return {
            "power": self.power,
            "door": self.door,
            "thermostat": self.thermostat
        }