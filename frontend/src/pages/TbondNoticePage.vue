<script setup lang="ts">
import AuctionNoticePanel from "@/components/AuctionNoticePanel.vue";
</script>

<template>
  <AuctionNoticePanel
    kind="tbond"
    title="T-Bond auction results"
    description="Checks CBK for the T-bond auctions (primary auctions and switches) around the day you pick and drafts a Word file for each. When the app is set to watch CBK, the Fixed Income analyst is emailed the Word file as soon as the results appear, so this page is only needed to check by hand."
  />
</template>
