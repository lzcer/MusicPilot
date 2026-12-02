<script setup lang="ts">
import { useWorkspace } from '../workspace'

const {
  searchDialog,
  searchSitesLoading,
  metadataSearchLoading,
  torrentSearchLoading,
  searchResultView,
  metadataCandidates,
  metadataHasMore,
  metadataPageLoading,
  metadataPageLoadFailed,
  selectedMedia,
  searchStats,
  hasSearchedTorrents,
  searchSiteFilter,
  searchPage,
  searchPageSize,
  torrentSearchConditionText,
  displayedSearchResults,
  resultSiteOptions,
  resultSortOptions,
  sortedSearchResults,
  pagedSearchResults,
  toggleSearchSort,
  selectSearchResultView,
  searchSortIcon,
  searchSortTitle,
  isActiveSearchSort,
  loadMoreMetadataCandidates,
  onMetadataLoadMoreIntersect,
  openSiteConfirm,
  mediaSummary,
  albumList,
  viewResult,
  searchResultType,
  openDownloadConfirm,
  formatSize
} = useWorkspace()
</script>

<template>
  <section class="search-page page-stack">
    <header class="search-page-heading">
      <div>
        <h1>搜索音乐</h1>
        <p>查找歌曲与专辑，选择站点搜索可下载的资源。</p>
      </div>
      <v-btn color="primary" prepend-icon="mdi-magnify" @click="searchDialog = true"> 搜索 </v-btn>
    </header>
    <div
      v-if="metadataSearchLoading || torrentSearchLoading || hasSearchedTorrents || selectedMedia"
      class="search-context"
      aria-label="当前搜索"
    >
      <v-chip v-if="metadataSearchLoading" class="loading-chip" color="info" variant="tonal">
        <v-progress-circular indeterminate size="16" width="2" />
        搜索媒体信息
      </v-chip>
      <div v-if="torrentSearchLoading || hasSearchedTorrents" class="torrent-status-panel">
        <div class="torrent-status-counts">
          <v-progress-circular v-if="torrentSearchLoading" indeterminate size="16" width="2" />
          <div class="search-result-view-toggle" role="group" aria-label="结果范围">
            <v-btn
              :class="{ 'search-result-view-button--active': searchResultView === 'raw' }"
              :aria-pressed="searchResultView === 'raw'"
              :disabled="torrentSearchLoading"
              size="small"
              variant="text"
              @click="selectSearchResultView('raw')"
            >
              原始 {{ searchStats.raw_count }}
            </v-btn>
            <v-btn
              :class="{
                'search-result-view-button--active': searchResultView === 'filtered'
              }"
              :aria-pressed="searchResultView === 'filtered'"
              size="small"
              variant="text"
              @click="selectSearchResultView('filtered')"
            >
              过滤后 {{ searchStats.filtered_count }}
            </v-btn>
          </div>
        </div>
      </div>
      <div v-if="selectedMedia" class="selected-media-summary">
        {{ mediaSummary(selectedMedia) }}
      </div>
      <div v-if="torrentSearchLoading" class="torrent-status-condition">
        {{ torrentSearchConditionText }}
      </div>
    </div>

    <div
      v-if="metadataSearchLoading || (searchSitesLoading && !searchDialog && !metadataCandidates.length)"
      class="loading-panel search-surface"
      role="status"
    >
      <v-progress-circular indeterminate color="primary" size="34" width="3" aria-hidden="true" />
      <span>{{ metadataSearchLoading ? '正在搜索媒体信息' : '正在加载可用站点' }}</span>
    </div>

    <div
      v-if="
        !metadataSearchLoading &&
        !searchSitesLoading &&
        !torrentSearchLoading &&
        !metadataCandidates.length &&
        !selectedMedia &&
        !hasSearchedTorrents
      "
      class="search-welcome search-surface"
    >
      <span class="search-welcome-icon"><v-icon icon="mdi-magnify" size="32" /></span>
      <h2>从一首喜欢的歌开始</h2>
      <p>点击右上方“搜索”，输入歌曲名或歌手。也可以直接搜索站点。</p>
    </div>

    <header
      v-if="metadataCandidates.length && !metadataSearchLoading"
      class="search-section-heading"
    >
      <h2>媒体信息 <span>{{ metadataCandidates.length }}</span></h2>
      <p v-if="searchSitesLoading && !searchDialog" class="d-flex align-center ga-2" role="status">
        <v-progress-circular indeterminate size="16" width="2" color="primary" aria-hidden="true" />
        正在加载可用站点
      </p>
      <p v-else>选择匹配的条目，继续确认专辑和搜索站点。</p>
    </header>
    <div
      v-if="metadataCandidates.length && !metadataSearchLoading"
      class="result-card-grid media-card-grid"
    >
      <article
        v-for="candidate in metadataCandidates"
        :key="`${candidate.source}-${candidate.external_id}-${candidate.title}-${candidate.artist}`"
        :class="{ 'media-card--in-library': candidate.exists_in_library }"
        class="media-card"
        role="button"
        tabindex="0"
        :aria-label="`${candidate.title} · ${candidate.artist || '未知艺人'}`"
        :aria-disabled="searchSitesLoading || undefined"
        @click="openSiteConfirm(candidate)"
        @keydown.enter.prevent="openSiteConfirm(candidate)"
        @keydown.space.prevent="openSiteConfirm(candidate)"
      >
        <span
          v-if="candidate.exists_in_library"
          class="media-card-library-mark"
          role="img"
          aria-label="已在库"
          title="已在库"
        >
          <v-icon color="success" icon="mdi-check-circle" size="30" />
        </span>
        <img
          v-if="candidate.cover_url"
          :src="candidate.cover_url"
          alt=""
          class="media-cover"
          loading="lazy"
        />
        <div v-else class="media-cover media-cover-placeholder" aria-hidden="true">
          <v-icon icon="mdi-music-note" size="32" />
        </div>
        <div class="media-card-body">
          <h3 :title="candidate.title">{{ candidate.title }}</h3>
          <p :title="candidate.artist || '未知艺人'">{{ candidate.artist || '未知艺人' }}</p>
          <div class="media-album-list">
            <div v-for="album in albumList(candidate)" :key="album" class="media-album">
              {{ album }}
            </div>
            <div v-if="!albumList(candidate).length" class="media-album">未知专辑</div>
          </div>
          <div class="media-card-tags">
            <v-chip size="small" variant="outlined" class="mp-info-badge">{{ candidate.release_date || '-' }}</v-chip>
            <v-chip size="small" variant="outlined" class="mp-info-badge">{{ albumList(candidate).length }} 个专辑</v-chip>
          </div>
        </div>
      </article>
    </div>
    <div
      v-if="
        metadataCandidates.length &&
        !metadataSearchLoading &&
        (metadataHasMore || metadataPageLoading || metadataPageLoadFailed)
      "
      v-intersect="onMetadataLoadMoreIntersect"
      class="metadata-load-more"
    >
      <v-progress-circular
        v-if="metadataPageLoading"
        indeterminate
        color="primary"
        size="24"
        width="2"
      />
      <v-btn
        v-else-if="metadataPageLoadFailed"
        prepend-icon="mdi-refresh" color="primary"
        variant="text"
        @click="loadMoreMetadataCandidates"
      >
        重新加载
      </v-btn>
    </div>

    <v-card
      v-if="torrentSearchLoading || hasSearchedTorrents || displayedSearchResults.length"
      class="search-panel"
    >
      <header class="search-results-heading">
        <h2>资源结果</h2>
        <span v-if="sortedSearchResults.length">{{ sortedSearchResults.length }} 条资源</span>
      </header>
      <div v-if="displayedSearchResults.length" class="search-result-controls">
        <v-select
          v-model="searchSiteFilter"
          :items="resultSiteOptions"
          label="站点"
          hide-details
          density="compact"
          variant="outlined"
          class="site-result-filter"
        />
        <div class="result-sort-field" aria-label="排序">
          <span class="result-sort-label">排序</span>
          <v-btn
            v-for="option in resultSortOptions"
            :key="option.value"
            :class="{ 'result-sort-button--active': isActiveSearchSort(option.value) }"
            :title="searchSortTitle(option.value)"
            class="result-sort-button"
            size="small"
            variant="text"
            @click="toggleSearchSort(option.value)"
          >
            <span>{{ option.title }}</span>
            <v-icon
              v-if="searchSortIcon(option.value)"
              :icon="searchSortIcon(option.value)"
              class="result-sort-icon"
              size="16"
            />
          </v-btn>
        </div>
      </div>
      <div v-if="torrentSearchLoading && !sortedSearchResults.length" class="loading-panel">
        <v-progress-circular indeterminate color="primary" size="34" width="3" />
        <span>正在搜索种子资源</span>
      </div>
      <div v-else-if="sortedSearchResults.length" class="result-card-grid">
        <article
          v-for="row in pagedSearchResults"
          :key="row.download_url"
          class="result-card"
          tabindex="0"
          :aria-label="`${row.title} · ${row.source}`"
          @click="openDownloadConfirm(row)"
          @keydown.enter.self.prevent="openDownloadConfirm(row)"
          @keydown.space.self.prevent="openDownloadConfirm(row)"
        >
          <div class="result-card-body">
            <div class="result-card-head">
              <h3>{{ row.title }}</h3>
            </div>
            <div class="result-card-source">
              <v-icon icon="mdi-server-network" size="22" />
              <span>{{ row.source }}</span>
            </div>
            <p class="result-card-subtitle">{{ row.subtitle || row.title }}</p>
            <div class="result-card-meta">
              <span
                ><v-icon icon="mdi-clock-outline" size="16" />{{ row.published_at || '-' }}</span
              >
              <span class="seeders"><v-icon icon="mdi-arrow-up" size="18" />{{ row.seeders }}</span>
              <span class="leechers"
                ><v-icon icon="mdi-arrow-down" size="18" />{{ row.leechers || 0 }}</span
              >
            </div>
            <div class="result-card-tags">
              <v-chip v-if="row.promotion" color="success" size="small" variant="flat">
                {{ row.promotion }}
              </v-chip>
              <v-chip size="small" variant="outlined" class="mp-info-badge">{{ row.source }}</v-chip>
              <v-chip
                v-if="searchResultType(row)"
                class="result-type-chip"
                color="info"
                size="small"
                variant="tonal"
              >
                类型 {{ searchResultType(row) }}
              </v-chip>
            </div>
          </div>
          <div class="result-card-footer">
            <v-chip color="primary" size="small" variant="flat">
              {{ formatSize(row.size_bytes) }}
            </v-chip>
            <v-btn
              icon="mdi-information-outline"
              color="primary"
              variant="text"
              size="small"
              title="查看原站点"
              aria-label="查看原站点"
              @click.stop="viewResult(row)"
            />
          </div>
        </article>
      </div>
      <div v-else-if="hasSearchedTorrents" class="search-empty">
        <v-icon icon="mdi-magnify" size="30" />
        <h3>暂无搜索结果</h3>
        <p>可以调整搜索条件、站点筛选或结果范围后再查看。</p>
      </div>
      <div v-if="sortedSearchResults.length" class="pagination-row">
        <v-select
          v-model="searchPageSize"
          :items="[10, 20, 50, 100]"
          label="每页"
          hide-details
          class="page-size"
        />
        <v-pagination
          v-model="searchPage"
          :length="Math.max(1, Math.ceil(sortedSearchResults.length / searchPageSize))"
          density="comfortable"
        />
      </div>
    </v-card>
  </section>
</template>

<style scoped>
.search-page {
  gap: 24px;
}
.search-page-heading,
.search-results-heading {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
}
.search-page-heading h1 {
  margin: 0;
  font-size: 26px;
  font-weight: 700;
  line-height: 1.3;
  letter-spacing: -0.6px;
}
.search-page-heading p,
.search-section-heading p {
  margin: 8px 0 0;
  color: var(--mp-text-muted);
  font-size: 13px;
  line-height: 1.6;
}
.search-page-heading > .v-btn {
  flex-shrink: 0;
}
.search-surface,
.search-context {
  padding: 20px;
  border: 1px solid var(--mp-border);
  border-radius: var(--mp-radius-panel);
  background: rgb(var(--v-theme-surface));
}
.search-context {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr);
  align-items: center;
  gap: 8px 16px;
  padding: 16px 20px;
}
.search-context > .loading-chip {
  grid-column: 1 / -1;
  justify-self: start;
}
.torrent-status-panel {
  grid-column: 1;
  min-width: 0;
  max-width: 100%;
  padding: 0;
  border: 0;
  background: transparent;
  color: rgb(var(--v-theme-primary));
}
.search-result-view-toggle {
  height: auto;
  padding: 3px;
  border: 1px solid var(--mp-border);
  border-radius: 10px;
  background: var(--mp-surface-soft);
}
.search-result-view-toggle .v-btn {
  height: 32px;
  border: 0;
  border-radius: 7px;
  color: var(--mp-text-muted);
}
.search-result-view-toggle .search-result-view-button--active {
  background: rgb(var(--v-theme-surface));
  color: rgb(var(--v-theme-primary));
  box-shadow: 0 1px 3px rgb(32 44 64 / 8%);
}
.torrent-status-condition {
  grid-column: 1 / -1;
  min-width: 0;
  white-space: normal;
  overflow-wrap: anywhere;
}
.selected-media-summary {
  grid-column: 2;
  min-width: 0;
  text-align: right;
  overflow-wrap: anywhere;
  color: var(--mp-text-muted);
  font-weight: 500;
}
.search-welcome,
.search-empty {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  text-align: center;
  padding: 40px 24px;
}
.search-welcome {
  min-height: 300px;
}
.search-welcome-icon {
  display: grid;
  place-items: center;
  width: 64px;
  height: 64px;
  margin-bottom: 20px;
  border-radius: 20px;
  background: var(--mp-primary-soft);
  color: rgb(var(--v-theme-primary));
}
.search-welcome h2,
.search-section-heading h2,
.search-results-heading h2 {
  margin: 0;
  font-size: 17px;
  font-weight: 600;
}
.search-welcome p,
.search-empty p {
  max-width: 380px;
  margin: 10px 0 0;
  color: var(--mp-text-muted);
  font-size: 13px;
  line-height: 1.8;
}
.search-section-heading h2 span {
  margin-left: 8px;
  color: var(--mp-text-muted);
  font-size: 13px;
  font-weight: 500;
}
.search-page .result-card-grid {
  grid-template-columns: repeat(auto-fill, minmax(min(100%, 300px), 1fr));
  gap: 16px;
  padding: 20px;
}
.search-page .media-card-grid {
  grid-template-columns: repeat(auto-fill, minmax(min(100%, 340px), 1fr));
  margin-top: -8px;
  padding: 0;
}
.media-card,
.result-card {
  min-width: 0;
  border-color: var(--mp-border);
  border-radius: 12px;
  transition: border-color 0.16s ease, box-shadow 0.16s ease;
}
.media-card {
  align-items: flex-start;
  gap: 16px;
  padding: 16px;
}
.media-card:hover,
.result-card:hover {
  border-color: rgba(var(--v-theme-primary), 0.4);
  box-shadow: 0 4px 16px rgb(32 44 64 / 5%);
  transform: none;
}
.media-card:focus-visible,
.result-card:focus-visible {
  outline: 2px solid rgb(var(--v-theme-primary));
  outline-offset: 3px;
}
.media-cover {
  flex: 0 0 96px;
  width: 96px;
  min-width: 0;
  height: 96px;
  border-radius: 10px;
}
.media-cover-placeholder {
  display: grid;
  place-items: center;
  background: var(--mp-primary-soft);
  color: rgb(var(--v-theme-primary));
}
.media-card-body {
  align-self: stretch;
  padding: 0;
}
.media-card--in-library .media-card-body {
  padding-right: 24px;
}
.media-card-library-mark {
  top: 12px;
  right: 10px;
  filter: none;
}
.media-card-body h3,
.result-card-head h3 {
  font-size: 15px;
  font-weight: 600;
  line-height: 1.55;
  color: rgb(var(--v-theme-on-surface));
  overflow-wrap: anywhere;
}
.media-card-tags {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}
.media-card-tags .v-chip {
  font-size: 11px;
}
.search-panel {
  min-width: 0;
  background: rgb(var(--v-theme-surface));
}
.search-results-heading {
  padding: 20px;
  border-bottom: 1px solid var(--mp-border);
}
.search-results-heading > span {
  color: var(--mp-text-muted);
  font-size: 12px;
}
.search-result-controls {
  justify-content: space-between;
  padding: 20px 20px 0;
  gap: 16px;
}
.result-sort-field {
  border-color: var(--mp-border);
  border-radius: 10px;
}
.result-sort-button--active {
  background: var(--mp-primary-soft);
}
.result-card-source {
  gap: 6px;
  margin-top: 10px;
  color: var(--mp-text-muted);
  font-size: 12px;
  font-weight: 500;
}
.result-card-subtitle {
  min-height: 0;
  margin-block: 10px 16px;
  color: var(--mp-text-muted);
  line-height: 1.65;
  overflow-wrap: anywhere;
}
.result-card-meta {
  justify-content: flex-start;
  flex-wrap: wrap;
  gap: 8px 14px;
  color: var(--mp-text-muted);
  font-size: 12px;
}
.result-card-meta > span:first-child {
  margin-right: auto;
}
.result-card-footer {
  justify-content: space-between;
  border-color: var(--mp-border);
  background: var(--mp-surface-soft);
}
.search-empty {
  min-height: 240px;
  color: var(--mp-text-muted);
}
.search-empty h3 {
  margin: 12px 0 0;
  font-size: 15px;
  font-weight: 500;
}
.pagination-row {
  flex-wrap: wrap;
  padding: 16px 20px;
  border-color: var(--mp-border);
}
.pagination-row :deep(.v-pagination__list) {
  flex-wrap: wrap;
}
@media (max-width: 600px) {
  .search-page {
    gap: 20px;
  }
  .search-page-heading {
    align-items: flex-start;
  }
  .search-context,
  .search-results-heading {
    padding: 16px;
  }
  .search-context {
    grid-template-columns: minmax(0, 1fr);
  }
  .selected-media-summary {
    grid-column: 1;
    text-align: left;
  }
  .search-page .result-card-grid {
    padding: 12px;
    gap: 12px;
  }
  .search-page .media-card-grid {
    padding: 0;
  }
  .search-result-controls {
    padding: 16px 12px 0;
  }
  .site-result-filter {
    max-width: none;
    flex-basis: 100%;
  }
  .result-sort-field {
    flex: 1 1 auto;
    justify-content: space-between;
  }
  .media-card {
    gap: 12px;
    padding: 14px;
  }
  .media-cover {
    flex-basis: 72px;
    width: 72px;
    height: 72px;
  }
  .pagination-row {
    justify-content: center;
    padding: 14px 8px;
  }
}
</style>
