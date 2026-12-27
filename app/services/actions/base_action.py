from abc import ABC, abstractmethod
from typing import Any, Dict

class BaseAction(ABC):
    # The visitor gets an error and the flow stops if this action fails, whatever the step's "critical" says.
    required = False
    # Outcomes are written to action_runs.
    recorded = True
    # The result is returned to the visitor's browser. Results may hold internal data, so this is off by default.
    public_result = False

    @abstractmethod
    async def execute(self, data: Dict[str, Any], params: Dict[str, Any]) -> Any:
        """Run the action. Raise an exception on failure.

        An HTTPException is an answer for the visitor, such as a wrong password, and always ends the flow.
        """
