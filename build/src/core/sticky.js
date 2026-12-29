/* 表格表头吸顶：antd 的 sticky top 相对滚动容器内容区上沿，容器带 padding 时
   表头上方会露出滚过的行；这里按最近滚动祖先的 padding-top 做负偏移，并把该容器
   交给 antd 以同步吸顶横向滚动条。无内部滚动容器（整页滚动）时偏移为 0。 */
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue';

export function useStickyHeader(sources = []) {
  const wrapRef = ref(null);
  const offsetHeader = ref(0);
  const container = ref(null);

  const update = () => {
    let p = wrapRef.value ? wrapRef.value.parentElement : null;
    let off = 0;
    let box = null;
    while (p && p !== document.body && p !== document.documentElement) {
      const cs = getComputedStyle(p);
      if (/(auto|scroll)/.test(cs.overflowY)) {
        off = -(parseFloat(cs.paddingTop) || 0);
        box = p;
        break;
      }
      p = p.parentElement;
    }
    offsetHeader.value = off;
    container.value = box;
  };

  const sticky = computed(() => ({
    offsetHeader: offsetHeader.value,
    getContainer: () => container.value || window,
  }));

  const schedule = () => nextTick(update);
  if (sources.length) watch(sources, schedule, { flush: 'post' });
  onMounted(() => {
    schedule();
    window.addEventListener('resize', schedule);
  });
  onBeforeUnmount(() => window.removeEventListener('resize', schedule));

  return { wrapRef, sticky, update };
}
