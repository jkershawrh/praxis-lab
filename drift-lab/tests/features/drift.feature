Feature: Drift Lab pipeline
  Scenario: route → price → prove
    Given a prompt "Write a Python function to reverse a string"
    When routed through drift-canary
    Then header X-Router-Label is present
    And meter increments cost via /spend/{caller}
    And gate verdict is available via /gate/audit
