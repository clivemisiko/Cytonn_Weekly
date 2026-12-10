<script setup lang="ts">
import AuctionNoticePanel from "@/components/AuctionNoticePanel.vue";
</script>

<template>
  <AuctionNoticePanel
    kind="tbill"
    title="T-bill performance"
    description="Checks CBK for the T-bill auction around the day you pick, compares it with the week before, and drafts the Word file. When the app is set to watch CBK, the Fixed Income analyst is emailed the Word file as soon as the results appear, so this page is only needed to check by hand."
  />
</template>
