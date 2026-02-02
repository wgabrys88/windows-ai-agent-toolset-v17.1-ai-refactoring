# Stateless AI Agent with HUD-Based Memory

## System Requirements

- Python 3.12+
- Windows 11 (Win32 API via ctypes)
- LM Studio 0.3.0+ serving vision-language model
- Model: qwen3-vl-2b-instruct or compatible VLM

## Architecture Overview

This system implements a stateless AI agent where memory persistence is achieved through visual overlay rendering rather than conversation history accumulation. The agent operates in a loop where each iteration is completely independent, with state encoded in the HUD overlay visible in the screenshot.

### Core Principles

1. **Stateless API Usage**: Every VLM call is a fresh request with no server-side conversation tracking. The model receives complete context through visual input only.

2. **HUD as Memory**: A transparent overlay window renders memory text on screen. The agent reads this text from screenshots to maintain state across iterations.

3. **Temporal Consistency**: Actions execute before HUD updates, ensuring the next frame shows action results with causal explanations.

4. **Screen Stability**: Capture waits for UI settlement to prevent reading half-rendered states.

### Data Flow

```
Screenshot (with HUD) → VLM + Tools Schema → Tool Call Response
    ↓
Extract [action + new_memory]
    ↓
Execute Action → Wait for Screen Settle
    ↓
Render new_memory to HUD → Next Iteration
```

## Architectural Components

### 1. Coordinate System

Normalized coordinates (0-1000 range) abstract physical screen resolution:
- Top-left: (0, 0)
- Bottom-right: (1000, 1000)

`CoordConverter` handles bidirectional mapping between normalized space and physical pixels, including Win32 65535-range absolute coordinates.

### 2. Input Synthesis

Win32 SendInput API for hardware-level event injection:
- Mouse: Move, click, drag with interpolated paths
- Keyboard: Unicode text input via UTF-16LE encoding
- Scroll: Wheel events with tick granularity

Action-specific delays empirically tuned for UI responsiveness.

### 3. Screen Capture

Direct desktop DC capture via GDI32:
- BGRA32 format acquisition
- Cursor compositing with hotspot correction
- Nearest-neighbor downsampling for model input size
- PNG encoding with DEFLATE compression

### 4. Stability Detection

Frame comparison with configurable threshold:
- Downsampled patch analysis (256x144)
- Pixel-difference ratio calculation
- Multi-sample stability requirement
- Timeout safety mechanism

### 5. HUD Overlay Management

Layered window architecture:
- WS_EX_LAYERED with alpha blending
- WS_EX_TRANSPARENT for input pass-through
- WS_EX_TOPMOST with reassertion pulses
- Per-pixel alpha compositing via UpdateLayeredWindow

Text rendering:
- Three-tier font hierarchy (priority/detail/fade)
- Outline text via multi-pass DrawText
- Word-wrap with GDI32 text metrics
- Background fill with alpha transparency

### 6. VLM Integration (Option B)

OpenAI-compatible tools API:
- JSON Schema with strict mode enforcement
- Tool definition sent per request (stateless)
- Conditional field requirements by tool type
- Server-side validation of constraints

Tool schema enforces:
- Tool enum: click, move, drag, type, scroll, done
- Memory array: 10-16 strings, max 90 chars each
- Coordinate bounds: 0-1000 normalized
- Text length: max 2000 characters
- Scroll delta: ±10000 range

### 7. Memory Management

Memory format:
- Array of 10-16 strings (enforced by schema)
- Present-tense causal statements
- Atemporal descriptions (no before/after)
- Self-awareness note about degradation

Memory flow:
- Initial HUD created with goal + baseline facts
- Each VLM response includes complete memory replacement
- Memory rendered to HUD after action execution
- Next screenshot shows action result + updated memory

## Linguistic Architecture

### System Prompt Design

Minimal instruction set:
- Role definition: Windows automation agent
- Memory constraints: size, format, tense
- Output format: tool call requirement
- Coordinate system specification
- Completion signal: done tool

No examples in prompt (schema handles format).

### Memory Semantics

Atemporal present tense enforces state-based reasoning:
- "X exists" (not "X was created")
- "Clicking Y opens Z" (causal relation)
- "Last memory may be incorrect" (epistemic uncertainty)

This prevents temporal confusion in stateless context where model has no actual past.

### Tool Call Protocol

Structured output via OpenAI function calling:
- Function name: execute_action
- Strict schema validation server-side
- Conditional requirements (if tool=X then require fields Y)
- Type coercion handled by API layer

## Programming Architecture

### Language Features (Python 3.12+)

- Type hints: `tuple[int, int]`, `list[str]`, `dict[str, Any]`
- Structural pattern matching: `match cmd.tool: case "click": ...`
- Dataclass slots: `@dataclass(slots=True)` for memory efficiency
- F-strings: for string interpolation
- Walrus operator: where beneficial for assignment expressions
- Exception groups: for error handling clarity

### Win32 API Integration

ctypes-based bindings:
- Direct DLL function calls without wrapper libraries
- Structure definitions matching Windows SDK
- Error handling via ctypes.get_last_error()
- Resource cleanup with context managers

DPI awareness:
- Shcore.SetProcessDpiAwareness(2) for per-monitor V2
- Fallback to user32.SetProcessDPIAware()
- Coordinate scaling handled in CoordConverter

### Memory Management

Resource lifecycle:
- GDI objects (DC, HBITMAP, HFONT) tracked and deleted
- Window handles destroyed in __exit__
- String_at for direct memory reading without copy
- Memoryview for zero-copy slice operations

### Optimization Techniques

1. **Caching**: `@cache` decorator for DLL handles and coordinate maps
2. **Memoryview**: Zero-copy buffer operations in downsample
3. **Bytearray**: Pre-allocated buffers for PNG encoding
4. **Nearest-neighbor**: O(n) downsampling instead of bilinear
5. **Structural sharing**: BGRA to RGB conversion via strided slicing

## Stateless API Implications

### Why Stateless Works Here

Traditional agentic systems maintain conversation history to preserve context. This system inverts the paradigm:

**Traditional**:
```
Agent memory → Conversation history (text)
             → API accumulates messages
             → Token context window limits scale
```

**This System**:
```
Agent memory → Visual overlay (rendered)
             → Screenshot includes memory
             → Each API call is independent
             → No context window accumulation
```

### Benefits

1. **No context window exhaustion**: Memory size fixed by screen space, not token budget
2. **Crash recovery**: Agent can resume from any screenshot with HUD
3. **Parallel execution**: Multiple agents with shared screen state
4. **Debugging**: Every frame is complete state snapshot
5. **Model portability**: Any VLM with tools support works

### Tradeoffs

1. **OCR dependency**: Model must accurately read HUD text
2. **Visual clutter**: Memory occupies screen real estate
3. **Memory capacity**: Limited to readable text density
4. **Cognitive load**: Model does vision + reasoning + memory rewrite
5. **Latency**: Full screenshot encoding per iteration

## LM Studio Configuration

### Server Setup

1. Load qwen3-vl-2b-instruct model
2. Enable OpenAI API compatibility server
3. Configure endpoint: http://localhost:1234/v1/chat/completions
4. Set conversation_id to avoid warnings (stateless-agent-singleton)

### Model Parameters

- Temperature: 1.5 (exploration vs exploitation balance)
- Max tokens: 800 (sufficient for tool call + 16-line memory)
- Top-p: 0.8 (nucleus sampling)
- Frequency penalty: 1.1 (discourage repetition in memory)

### Tools Support

LM Studio must support OpenAI-compatible function calling:
- Tool definitions in request payload
- Strict schema validation (if supported)
- tool_choice to force function use
- Response contains tool_calls array

Check LM Studio logs for schema validation warnings.

## Usage

```bash
python main.py
```

Prompts:
1. Use default task or enter custom
2. 3-second delay before execution starts
3. Agent runs until "done" tool called

Screenshots saved to: `dump/run_YYYYMMDD_HHMMSS/stepNNN.png`

## Extending the System

### Adding New Tools

1. Add tool name to enum in schema
2. Define required parameters in schema properties
3. Add case in ActionExecutor.execute()
4. Return appropriate delay constant

### Adjusting Memory Capacity

Modify schema minItems/maxItems:
```python
"memory": {
    "minItems": 20,  # More memory lines
    "maxItems": 30
}
```

Update HUD rendering to handle larger text blocks.

### Custom Coordinate Systems

Subclass CoordConverter for:
- Multi-monitor setups
- Virtual desktop coordination
- Relative positioning within windows

### Vision Model Swap

Replace MODEL_NAME with any LM Studio-compatible VLM:
- Ensure tools API support
- Adjust max_tokens for model vocabulary
- Test OCR accuracy on HUD text

## Failure Modes

1. **HUD Occlusion**: Notification covers memory text → model hallucinates state
2. **Action Failure**: Click executes but element moved → memory claims success falsely
3. **Screen Settle Timeout**: UI animation exceeds SETTLE_MAX_S → capture mid-animation
4. **Parse Failure**: Model outputs invalid tool call → iteration skipped
5. **Topmost Steal**: Fullscreen app covers HUD → memory lost

Mitigations:
- Increase OVERLAY_REASSERT_PULSES
- Add sentinel pixels in HUD for presence validation
- Implement action success verification
- Reduce SCREENSHOT_QUALITY to speed up cycle

## Performance Characteristics

Typical iteration timing (1536x864 capture):
- Screenshot capture: 15-30ms
- Downsample + PNG encode: 40-60ms
- VLM inference: 800-2000ms (model/hardware dependent)
- Action execution: 100-1200ms (action-specific delay)
- Screen settle: 0-2500ms (UI-dependent)
- HUD render: 5-15ms

Total: ~1-6 seconds per iteration

Bottleneck: VLM inference time

Optimization target: Reduce screenshot resolution (SCREENSHOT_QUALITY=2)

## Theoretical Implications

This architecture demonstrates:

1. **Environmental State Encoding**: Agent state can persist in environment rather than computation substrate
2. **Stateless Statefulness**: Apparent statefulness emerges from stateless operations over visual feedback loop
3. **Memory Externalization**: Cognitive offloading to perceptual system rather than working memory
4. **Causal Loop Stability**: Action → State Change → Observation → Memory Update → Action forms stable attractor

This is analogous to:
- Stigmergy in insect colonies (pheromone trails as environmental memory)
- Memento pattern in software (externalized state snapshots)
- Loop quantum gravity (stateless evolution with relational observables)

The system is a practical implementation of embodied cognition where memory is not internal representation but environmental affordance.

## Limitations

1. **Single Machine**: Requires Windows 11, no remote execution
2. **Single Monitor**: Primary display only (extendable)
3. **No Concurrency**: One agent per machine (solvable with multiple HUDs)
4. **Vision Dependency**: Requires accurate OCR of HUD text
5. **No Planning**: Greedy action selection, no lookahead search
6. **No Learning**: No weight updates, no experience replay

Future work:
- Multi-agent coordination via shared HUD protocol
- Hierarchical memory (compressed old states)
- Action success prediction model
- Cross-machine state synchronization via screenshots

## License

Single-machine research prototype. No distribution restrictions.

## References

- OpenAI API Specification: https://platform.openai.com/docs/api-reference
- Win32 API Documentation: https://learn.microsoft.com/windows/win32/
- LM Studio: https://lmstudio.ai/
- Qwen-VL: https://github.com/QwenLM/Qwen-VL