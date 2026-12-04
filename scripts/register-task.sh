#!/usr/bin/env bash
# Registers a new revision of an ECS task definition with a different image, and prints its ARN.
# Usage: scripts/register-task.sh <family> <image>
set -euo pipefail
family="$1"
image="$2"

aws ecs describe-task-definition --task-definition "$family" --query taskDefinition --output json \
  | jq --arg image "$image" '
      .containerDefinitions[0].image = $image
      | del(.taskDefinitionArn, .revision, .status, .requiresAttributes, .compatibilities,
            .registeredAt, .registeredBy)' \
  > /tmp/taskdef.json

aws ecs register-task-definition --cli-input-json file:///tmp/taskdef.json \
  --query taskDefinition.taskDefinitionArn --output text
