#!/usr/bin/env bash
# Vercel `ignoreCommand`: decide whether this commit needs a dashboard build.
#
# EXIT CODES ARE INVERTED FROM THE USUAL CONVENTION (Vercel's contract):
#   exit 0 -> SKIP the build
#   exit 1 -> BUILD
#
# WHY THIS EXISTS
# A dashboard build runs `evidence sources`, which fires one SQL query per file in
# dashboard/sources/supabase/ (150 on 2026-10-13) at the production Supabase
# and takes 25-45 minutes. Vercel builds every commit on
# every branch, so a commit that touches only tests/ or .github/ paid that full
# price for an identical output.
#
# That waste is not free, it is actively harmful. On 2026-08-26 four builds
# overlapped: shared queries slowed 5x (aging_buckets 12s -> 103s), two builds
# hit BUILD_EXCEEDED_MAXIMUM_TIME, and — worst — the concurrent scans of
# cvm_fi_perfil blocked `ALTER TABLE cvm_fi_perfil ADD COLUMN` in the schema
# apply until the server killed it, so migration 14 and every later migration
# never ran. Three of those four builds were for commits that did not touch the
# dashboard at all.
#
# WHAT STILL TRIGGERS A BUILD
#   - anything under dashboard/   (the site itself)
#   - vercel.json                 (build config)
#   - this script                 (so a change to the rule is always exercised)
# Preview exception: dependabot/* branches skip even when dashboard/ changed.
# Those PRs only rewrite lockfiles; the 45-minute Evidence rebuild cannot
# change the published snapshot, and it is what blocked merge on PR #230.
# Production (including the daily deploy hook) still always builds.
#
# WHAT WE DIFF AGAINST
# An ordinary commit is compared with its parent, HEAD^.
#
# A preview whose tip MERGES main INTO THE BRANCH is compared with HEAD^2, the
# main commit it merged (#1579). HEAD^ is the old tip of the branch there, so a
# HEAD^ diff lists what came from main: on 2026-12-29 #1505 and #1551 changed no
# watched file, and each paid a full build for 4 files of main. HEAD^2 is already
# contained in HEAD, so `git diff HEAD^2 HEAD` is exactly what the pull request
# changes on top of main, commits before the merge included. Both parents are one
# step from HEAD, so a clone that holds HEAD^ holds HEAD^2: no merge base and no
# particular clone depth is needed.
#
# This only works if HEAD^2 IS a commit of main. After a merge of another feature
# branch, the HEAD^2 diff would hide the changes of that branch, which the pull
# request also ships. The clone has no origin/main to ask, so two things must
# agree (merged_main below): the merge subject names main, and HEAD^2 looks like
# what GitHub writes on main for a merged pull request. Any other merge is
# compared with EVERY parent and builds if one of the diffs is not empty.
#
# An earlier version of this file tried VERCEL_GIT_PREVIOUS_SHA (the SHA of the
# last successful deployment) on the theory that HEAD^ misses a dashboard change
# buried under a later commit. That failure needs several NON-merge commits
# pushed straight to main, which this repo's PR workflow does not produce, and
# the variable turned out to be unusable anyway: Vercel clones shallow, so the
# commit is absent, and fetching it is REFUSED on the build runner —
#     fetched previous SHA = no (fetch refused; falling back)
# on deployment 528UqNVSMVnfCcQqtL4LmkgtHHWB. Both attempts were dead code that
# still looked like a fix. Removed rather than left in as decoration.
#
# The residual gap is real but small: on a multi-commit FEATURE BRANCH, a
# preview build can skip when an earlier commit touched the dashboard and the
# tip is an ordinary commit that did not. Preview builds are not the published
# site, and the next production build includes the change.
#
# PRODUCTION ALWAYS BUILDS; PREVIEWS ARE PATH-FILTERED
# The dashboard is a static snapshot: new rows in Supabase only reach it when
# a build runs. The daily ingest workflow POSTs a Vercel deploy hook after every
# successful scheduled run (.github/workflows/daily_ingest.yml; manual runs opt
# in with rebuild_dashboard=true), which is better timed than a human push — it
# runs when no other build is competing for the database.
#
# NOTE, since 2026-09-17: a merge to main no longer produces a production
# deployment at all — vercel.json sets git.deploymentEnabled.main = false. That
# is a DIFFERENT layer from this script, which only decides whether a
# deployment that already exists should build. Both are needed and neither
# replaces the other: without the config the hook competes with one full build
# per merge (six merges in fifteen minutes queued fourteen deployments on
# 2026-09-17), and without the rule below the hook's own deployment would be
# skipped for having nothing to diff. So production still always builds here —
# the only production deployments left are the ones the hook creates.
#
# A deploy hook fires on a COMMIT THAT DID NOT CHANGE. That is the entire point
# of it, and it is why a pure path-diff rule can never let one through:
# measured 2026-08-29 01:40 UTC, the hook returned 201, created deployment
# dpl_DosS5xPKtYoroMGREr6XyaV4yYPq on main@9664535, this script found no
# dashboard change, and the deployment went straight to CANCELED. The hook had
# never once refreshed the site.
#
# Vercel publishes no deploy-hook flag to branch on (searched, not assumed), so
# the rule keys on WHAT IS BEING DEPLOYED instead of what triggered it:
#
#   VERCEL_ENV = production  -> ALWAYS BUILD.
#       This is the published site. It covers merges to main AND deploy hooks,
#       because a hook on the production branch produces a production
#       deployment (dpl_DosS5x... carried target=production). Publishing a
#       stale site to save a build is the wrong trade: the cost of a needless
#       production build is ~20 minutes, the cost of a skipped one is a site
#       showing data that no longer matches the warehouse.
#
#   anything else (preview)  -> path-filtered, as before.
#       Preview builds are not the published site, so the old economics still
#       hold. This is also where the 2026-08-26 damage came from: four
#       CONCURRENT preview builds, three of them for commits that never
#       touched dashboard/.
#
# Both values are measured, not assumed: preview builds log VERCEL_ENV=preview
# (deployment 74M4NwxieHVnm8JJBhomBV6dwcyY), and the hook deployment above was
# created with target=production.
#
# FAIL-OPEN
# Every uncertain case builds. A needless build costs 30 minutes; a wrongly
# skipped one silently ships a stale or broken site.
set -uo pipefail

WATCHED=(dashboard vercel.json scripts/vercel_should_build.sh)

build()  { echo "BUILD: $1";  exit 1; }
skip()   { echo "SKIP: $1";   exit 0; }

# Decision log. Printed before any exit so a skipped build still records why,
# and so a deploy-hook deployment reveals which variables distinguish it.
echo "vercel_should_build: deciding"
echo "  VERCEL_GIT_COMMIT_SHA   = ${VERCEL_GIT_COMMIT_SHA:-<unset>}"
echo "  VERCEL_GIT_PREVIOUS_SHA = ${VERCEL_GIT_PREVIOUS_SHA:-<unset>}"
echo "  VERCEL_GIT_COMMIT_REF   = ${VERCEL_GIT_COMMIT_REF:-<unset>}"
echo "  VERCEL_ENV              = ${VERCEL_ENV:-<unset>}"
echo "  HEAD                    = $(git rev-parse --short HEAD 2>/dev/null || echo '<no HEAD>')"

# Production is the published site: never skip it. This is what lets the daily
# deploy hook refresh the data — see the header.
if [ "${VERCEL_ENV:-}" = "production" ]; then
    build "VERCEL_ENV=production — the published site always rebuilds, so a
     deploy-hook data refresh is never skipped for having an unchanged commit"
fi

# Dependabot PRs only rewrite lockfiles. A preview still runs `evidence sources`
# (one query per source file, 25-45 min) because dashboard/package-lock.json is
# watched, and
# that rebuild cannot change the published snapshot. Measured on PR #230
# (2026-09-15): the qs 6.15.3 → 6.16.0 preview died at
# BUILD_EXCEEDED_MAXIMUM_TIME after 45 minutes, which is what blocked merge —
# GitHub tests were green and the branch was MERGEABLE. Production still
# rebuilds on merge (the check above).
case "${VERCEL_GIT_COMMIT_REF:-}" in
    dependabot/*)
        skip "dependabot preview — lockfile bump; production rebuilds on merge"
        ;;
esac

# True when HEAD is a merge of main into the branch. $1 is HEAD's second parent.
# The subjects are the defaults of git and of GitHub's "Update branch", plus the
# short "Merge main" / "Merge origin/main". A subject that says more ("Merge main
# and x") does not match, and neither does the main of another repository.
merged_main() {
    local subject second
    local names_main="^Merge (branch 'main'|remote-tracking branch 'origin/main'|(origin/)?main)( into [^ ]+)?\$"
    local on_main='^noreply@github\.com (Merge pull request #[0-9]+ from .+|.+ \(#[0-9]+\))$'
    subject=$(git log -1 --format=%s HEAD 2>/dev/null) || return 1
    second=$(git log -1 --format='%ce %s' "$1" 2>/dev/null) || return 1
    [[ "$subject" =~ $names_main && "$second" =~ $on_main ]]
}

# Parents as the commit object records them. `git log` and HEAD^ hide the parents
# that a shallow clone cut off, and a hidden parent must build, not be ignored.
parents=()
while read -r key value; do
    [ -n "$key" ] || break
    [ "$key" = "parent" ] && parents+=("$value")
done < <(git cat-file commit HEAD 2>/dev/null)

if [ "${#parents[@]}" -eq 0 ]; then
    build "no parent commit available (first commit, or no readable HEAD)"
fi
for parent in "${parents[@]}"; do
    git cat-file -e "$parent^{commit}" 2>/dev/null ||
        build "parent $parent is not in this clone (shallow), so nothing can prove a skip"
done

if [ "${#parents[@]}" -eq 2 ] && merged_main "${parents[1]}"; then
    bases=("${parents[1]}")
    echo "  diff base               = HEAD^2 (the main commit this branch merged)"
elif [ "${#parents[@]}" -gt 1 ]; then
    bases=("${parents[@]}")
    echo "  diff base               = every parent (a merge not proven to be of main)"
else
    bases=("${parents[0]}")
    echo "  diff base               = HEAD^"
fi

for base in "${bases[@]}"; do
    changed=$(git diff --name-only "$base" HEAD -- "${WATCHED[@]}" 2>/dev/null)
    status=$?

    if [ "$status" -ne 0 ]; then
        build "could not diff $base..HEAD (git exited $status)"
    fi

    if [ -n "$changed" ]; then
        build "watched paths changed since $base:
$changed"
    fi
done

skip "no change under ${WATCHED[*]} since ${bases[*]} — the built site would be
     byte-identical. NOTE: a deploy hook fired for a data refresh also lands
     here, because the commit itself is unchanged. If this run WAS a deploy
     hook, the variables logged above are the evidence for a rule that lets it
     through; see the header."
