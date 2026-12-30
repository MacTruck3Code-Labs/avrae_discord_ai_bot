# Disabled inherited private-data workflows

The original upstream private gamedata test and slash-command approval workflows are preserved in this
non-executable documentation directory. They must not be run in this fork without explicit authorization
for the data source and credentials. The public/synthetic regular test and lint workflows remain active.
The M1 self-host smoke uses only local generated test credentials and does not access upstream private
gamedata. On branches before this change merges, the upstream issue-comment workflow may still be registered
on the default branch. Do not use its `/ci-approve` command.
