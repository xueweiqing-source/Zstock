/* echarts 按需注册：只引真正用到的图表与组件（整包 import 会让 bundle 大 2~3 倍）。
 * 集中在一处注册，避免每个页面各写一遍 echarts.use() 导致组件注册漂移。 */
import * as echarts from 'echarts/core';
import { CandlestickChart, BarChart, LineChart } from 'echarts/charts';
import {
  GridComponent, TooltipComponent, DataZoomComponent,
  VisualMapComponent, MarkLineComponent, LegendComponent,
} from 'echarts/components';
import { CanvasRenderer } from 'echarts/renderers';

echarts.use([
  CandlestickChart, BarChart, LineChart,
  GridComponent, TooltipComponent, DataZoomComponent,
  VisualMapComponent, MarkLineComponent, LegendComponent,
  CanvasRenderer,
]);

export { echarts };
