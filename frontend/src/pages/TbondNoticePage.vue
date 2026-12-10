<script setup lang="ts">
import AuctionNoticePanel from "@/components/AuctionNoticePanel.vue";
import { getTbondNotices, tbondDocxUrl } from "@/lib/api";
</script>

<template>
  <AuctionNoticePanel
    title="T-Bond auction results"
    description="Checks CBK for the T-bond auctions (primary auctions and switches) held in the week and drafts a Word file for each. Any day of the week works."
    :load="getTbondNotices"
    :docx-url="tbondDocxUrl"
  />
</template>
