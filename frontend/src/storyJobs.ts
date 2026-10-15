import type { Config, Job } from "./api";

export function isStoryJob(job?: Job): job is Job {
  return !!job && (job.mode === "story" || (job.mode === "faceless" && job.config.faceless?.source_mode === "generated"));
}

export function storyConfigOfJob(job: Job): Config {
  return job.mode === "faceless" ? { ...job.config.faceless.story_config, mode: "faceless" } : job.config;
}
