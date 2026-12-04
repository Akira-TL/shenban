import { fileURLToPath } from "node:url";
import { defineConfig } from "vite";

export default defineConfig({
  build: {
    rolldownOptions: {
      input: {
        index: fileURLToPath(new URL("./index.html", import.meta.url)),
        account: fileURLToPath(new URL("./account.html", import.meta.url)),
        demoPortal: fileURLToPath(new URL("./pages/demo-portal/index.html", import.meta.url)),
        prdWorkspace: fileURLToPath(new URL("./pages/prd-workspace/index.html", import.meta.url)),
        guardianHome: fileURLToPath(new URL("./pages/guardian-home/index.html", import.meta.url)),
        parentOverview: fileURLToPath(
          new URL("./pages/parent-overview/index.html", import.meta.url),
        ),
        parentTrends: fileURLToPath(new URL("./pages/parent-trends/index.html", import.meta.url)),
        parentAnalysis: fileURLToPath(
          new URL("./pages/parent-analysis/index.html", import.meta.url),
        ),
        parentReports: fileURLToPath(new URL("./pages/parent-reports/index.html", import.meta.url)),
        planEditor: fileURLToPath(new URL("./pages/plans/index.html", import.meta.url)),
        trainingCenter: fileURLToPath(
          new URL("./pages/training-center/index.html", import.meta.url),
        ),
        trainingPractice: fileURLToPath(new URL("./pages/practice/index.html", import.meta.url)),
        companion: fileURLToPath(new URL("./pages/companion/index.html", import.meta.url)),
        rewardsOutfit: fileURLToPath(new URL("./pages/rewards-outfit/index.html", import.meta.url)),
        rewardsShop: fileURLToPath(new URL("./pages/rewards-shop/index.html", import.meta.url)),
        rewardsPreview: fileURLToPath(
          new URL("./pages/rewards-preview/index.html", import.meta.url),
        ),
        rewardsBadges: fileURLToPath(new URL("./pages/rewards-badges/index.html", import.meta.url)),
        rewardsBadge: fileURLToPath(new URL("./pages/rewards-badge/index.html", import.meta.url)),
        personalVoiceIntro: fileURLToPath(
          new URL("./pages/personal-voice-intro/index.html", import.meta.url),
        ),
        personalVoiceCapture: fileURLToPath(
          new URL("./pages/personal-voice-capture/index.html", import.meta.url),
        ),
        personalVoiceReview: fileURLToPath(
          new URL("./pages/personal-voice-review/index.html", import.meta.url),
        ),
        personalVoiceSelection: fileURLToPath(
          new URL("./pages/personal-voice-selection/index.html", import.meta.url),
        ),
        deviceSearch: fileURLToPath(new URL("./pages/device-search/index.html", import.meta.url)),
        deviceManagement: fileURLToPath(
          new URL("./pages/device-management/index.html", import.meta.url),
        ),
        atomLab: fileURLToPath(new URL("./pages/atom-lab/index.html", import.meta.url)),
        parentMessages: fileURLToPath(
          new URL("./pages/parent-messages/index.html", import.meta.url),
        ),
        therapist: fileURLToPath(new URL("./pages/therapist/index.html", import.meta.url)),
        therapistAssessments: fileURLToPath(
          new URL("./pages/therapist-assessments/index.html", import.meta.url),
        ),
        therapistAssessmentTask: fileURLToPath(
          new URL("./pages/therapist-assessment-task/index.html", import.meta.url),
        ),
        therapistReport: fileURLToPath(
          new URL("./pages/therapist-report/index.html", import.meta.url),
        ),
        therapistSamples: fileURLToPath(
          new URL("./pages/therapist-samples-analysis/index.html", import.meta.url),
        ),
        therapistAnnotations: fileURLToPath(
          new URL("./pages/therapist-samples-annotations/index.html", import.meta.url),
        ),
        collaborationOverview: fileURLToPath(
          new URL("./pages/collaboration-overview/index.html", import.meta.url),
        ),
        collaborationChildren: fileURLToPath(
          new URL("./pages/collaboration-children/index.html", import.meta.url),
        ),
        collaborationTrends: fileURLToPath(
          new URL("./pages/collaboration-trends/index.html", import.meta.url),
        ),
        collaborationBatches: fileURLToPath(
          new URL("./pages/collaboration-batches/index.html", import.meta.url),
        ),
        collaborationTasks: fileURLToPath(
          new URL("./pages/collaboration-tasks/index.html", import.meta.url),
        ),
        collaborationNotifications: fileURLToPath(
          new URL("./pages/collaboration-notifications/index.html", import.meta.url),
        ),
        opsDatasets: fileURLToPath(new URL("./pages/ops-datasets/index.html", import.meta.url)),
        opsTraining: fileURLToPath(new URL("./pages/ops-training/index.html", import.meta.url)),
        opsModelsOverview: fileURLToPath(
          new URL("./pages/ops-models-overview/index.html", import.meta.url),
        ),
        opsModelVersions: fileURLToPath(
          new URL("./pages/ops-models-versions/index.html", import.meta.url),
        ),
        opsReleases: fileURLToPath(new URL("./pages/ops-releases/index.html", import.meta.url)),
        opsMonitoring: fileURLToPath(
          new URL("./pages/ops-monitoring-service/index.html", import.meta.url),
        ),
        opsLogs: fileURLToPath(new URL("./pages/ops-monitoring-logs/index.html", import.meta.url)),
        onboarding: fileURLToPath(new URL("./onboarding.html", import.meta.url)),
        children: fileURLToPath(new URL("./children.html", import.meta.url)),
        records: fileURLToPath(new URL("./expression-records.html", import.meta.url)),
        recognitionCollection: fileURLToPath(
          new URL("./recognition-collection.html", import.meta.url),
        ),
        recognitionProfile: fileURLToPath(
          new URL("./pages/recognition-profile/index.html", import.meta.url),
        ),
        invitationAcceptance: fileURLToPath(
          new URL("./invitation-acceptance.html", import.meta.url),
        ),
        team: fileURLToPath(new URL("./team.html", import.meta.url)),
        family: fileURLToPath(new URL("./family.html", import.meta.url)),
        reading: fileURLToPath(new URL("./pages/reading/index.html", import.meta.url)),
      },
    },
  },
  server: {
    host: "127.0.0.1",
    proxy: {
      "/api": "http://127.0.0.1:8765",
      "/v1": "http://127.0.0.1:8765",
      "/demo": "http://127.0.0.1:8765",
    },
  },
});
