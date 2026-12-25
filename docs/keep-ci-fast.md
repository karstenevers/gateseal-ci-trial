# Keep CI fast

On GitHub, the generated workflow already checks only the files that an event changed, and cancels the run of a pull request's older commit. These steps make the gate faster, the largest effect first.

1. **Find the slow check.** Each gate reports its time and names its slowest check. Set a [time budget](ci-gate.md#time-budget) in the policy, and the gate warns when it takes longer.
2. **Speed up that check.** In a gate with tests, the test run is often the slowest check. Run the [Python tests on all cores](built-in-tools.md#what-you-can-change), and keep slow tests out of the default run with the test tool's own settings.
3. **Use a larger machine.** On GitHub, [`runs_on`](policy-contract.md#ci) takes the labels of a larger runner or of a runner of your own. On Azure Pipelines, `pool` names a pool of your own agents. See the [machine requirements](ci-gate.md#machine-requirements).
4. **Check each merge one time.** A rule that requires an up-to-date branch makes each merge start the checks of the other pull requests again. A GitHub [merge queue](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/configuring-pull-request-merges/managing-a-merge-queue) makes that rule unnecessary, because the queue checks each pull request together with the changes ahead of it. The gate checks each [merge group](ci-gate.md#what-the-gate-checks) of the queue. GitHub offers a merge queue only for a repository of an organization.
5. **Order your own jobs.** [Run the gate in your own workflow](github-ci.md#run-the-gate-in-your-own-workflow), and start slow jobs only after the gate passes. Your workflow then owns the triggers and the cancelling, because the generated file has neither. Add a `concurrency` setting with `cancel-in-progress`, and a `merge_group` trigger if you use a merge queue:

    ```yaml
    jobs:
      gateseal:
        uses: ./.github/workflows/gateseal.yml
        secrets: inherit
      end-to-end:
        needs: gateseal
        # The rest of your slow job.
    ```
