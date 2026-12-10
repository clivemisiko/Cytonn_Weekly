<script setup lang="ts">
import AuctionNoticePanel from "@/components/AuctionNoticePanel.vue";
import { getTbillNotices, tbillDocxUrl } from "@/lib/api";
</script>

<template>
  <AuctionNoticePanel
    title="T-bill performance"
    description="Checks CBK for the T-bill auction held in the week, compares it with the week before, and drafts the Word file. Any day of the week works."
    :load="getTbillNotices"
    :docx-url="tbillDocxUrl"
  />
</template>
